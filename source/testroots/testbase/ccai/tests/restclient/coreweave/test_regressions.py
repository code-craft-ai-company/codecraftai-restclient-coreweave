"""
    .. module:: test_regressions
        :platform: Darwin, Linux, Unix, Windows
        :synopsis: Regression tests for the December 2026 fixes — unusable
                   success bodies (MYT-780), constructor aspects honoured
                   (MYT-453) and Aspects-driven task-handle polling (D31).

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2026, Code Craft AI LLC"
__credits__ = []


from ccai import testbase


from typing import Any, List

import requests_mock as rm_module

from requests.exceptions import ConnectTimeout, ReadTimeout

from ccai.restclient.coreweave.aspectscoreweave import AspectsCoreweave
from ccai.restclient.coreweave.apigroups.groupsupport import (
    collect_paged_items
)
from ccai.restclient.coreweave.coreweaveclient import CoreweaveClient
from ccai.restclient.coreweave.exceptions.coreweaveerrors import (
    CoreweaveError
)
from ccai.restclient.coreweave.model.coreweaveoperationresult import (
    CoreweaveOperationResult
)
from ccai.restclient.coreweave.model.coreweavetaskhandle import (
    CoreweaveTaskHandle
)

from .testsupport import (
    BASE, TEST_HOST, TEST_ORG, TEST_PROJECT, make_client, make_credential
)


# ----------------------------------------------------------------------
# MYT-780: unusable success bodies are errors, not empty results
# ----------------------------------------------------------------------

def test_non_json_success_body_is_an_error():
    client = make_client()
    with rm_module.Mocker() as mock:
        mock.get("{}/v1/ssh-keys".format(BASE), status_code=200,
                 text="<html>maintenance</html>",
                 headers={"Content-Type": "text/html"})
        with testbase.raises(CoreweaveError):
            client.request_json(method="GET", segments=("v1", "ssh-keys"),
                                params=None, body=None)
    return


def test_non_object_json_body_is_an_error():
    client = make_client()
    with rm_module.Mocker() as mock:
        mock.get("{}/v1/ssh-keys".format(BASE), status_code=200,
                 json=[{"id": "k"}])
        with testbase.raises(CoreweaveError):
            client.request_json(method="GET", segments=("v1", "ssh-keys"),
                                params=None, body=None)
    return


def test_empty_success_body_is_an_empty_dict():
    client = make_client()
    with rm_module.Mocker() as mock:
        mock.delete("{}/v1/ssh-keys/k1".format(BASE), status_code=204)
        decoded = client.request_json(method="DELETE",
                                      segments=("v1", "ssh-keys", "k1"),
                                      params=None, body=None)

    assert decoded == {}
    return


def test_null_operation_status_is_a_typed_error():
    with testbase.raises(CoreweaveError):
        CoreweaveOperationResult.from_payload(
            payload={"id": "op-1", "status": None})
    return


def test_cursor_cycle_is_reported_not_truncated():
    pages = {None: {"items": [1], "next_cursor": "a"},
             "a": {"items": [2], "next_cursor": "a"}}

    def fetch_page(params):
        rtnval = pages[params.get("cursor")]
        return rtnval

    with testbase.raises(CoreweaveError):
        collect_paged_items(fetch_page=fetch_page)
    return


# ----------------------------------------------------------------------
# MYT-453: the constructor aspects apply when a call omits aspects
# ----------------------------------------------------------------------

def test_constructor_aspects_apply_when_call_omits_them():
    aspects = AspectsCoreweave(kubeconfig_ttl_seconds=120)
    client = CoreweaveClient(credential=make_credential(),
                             organization_id=TEST_ORG,
                             project_id=TEST_PROJECT,
                             host=TEST_HOST, aspects=aspects)

    with rm_module.Mocker() as mock:
        mock.post("{}/v1/clusters/c1/kubeconfig".format(BASE),
                  status_code=500, json={"detail": "stop here"})
        try:
            client.kubeconfigs.issue(cluster_id="c1")
        except Exception:
            pass
        sent = mock.request_history[0].json()

    assert sent == {"ttl_seconds": 120}
    assert client.resolve_aspects(aspects=None) is aspects
    return


def test_task_handle_defaults_to_constructor_aspects():
    aspects = AspectsCoreweave(operation_poll_interval_seconds=1,
                               operation_poll_timeout_seconds=2)
    client = CoreweaveClient(credential=make_credential(),
                             organization_id=TEST_ORG,
                             project_id=TEST_PROJECT,
                             host=TEST_HOST, aspects=aspects)

    handle = client.task_handle(operation_id="op-1")

    assert handle._client_aspects is aspects
    return


# ----------------------------------------------------------------------
# D31: which failed polls are repeated comes from the caller's aspects
# ----------------------------------------------------------------------

class _FailingOperationsGroup:
    """
        A stand-in for :class:`OperationsGroup` that raises the queued
        exceptions before answering with a terminal status.
    """

    def __init__(self, *, failures: List[BaseException]) -> None:
        self._failures = list(failures)
        self.calls = 0
        return

    def get(self, *, operation_id: str,
            aspects: Any) -> CoreweaveOperationResult:
        self.calls = self.calls + 1
        if len(self._failures) > 0:
            raise self._failures.pop(0)

        rtnval = CoreweaveOperationResult(operation_id=operation_id,
                                          status="succeeded")
        return rtnval


def test_wait_repeats_an_allowed_connection_failure():
    group = _FailingOperationsGroup(failures=[ConnectTimeout("connect")])
    aspects = AspectsCoreweave(operation_poll_interval_seconds=0,
                               operation_poll_timeout_seconds=30)
    handle = CoreweaveTaskHandle(operation_id="op-1", operations_group=group,
                                 client_aspects=aspects)

    result = handle.wait(aspects=aspects)

    assert group.calls == 2
    assert result.task_id == "op-1"
    return


def test_wait_propagates_a_failure_the_aspects_do_not_allow():
    # A read timeout may follow a delivered request; the default aspects
    # accept only connect-phase failures.
    group = _FailingOperationsGroup(failures=[ReadTimeout("read")])
    aspects = AspectsCoreweave(operation_poll_interval_seconds=0,
                               operation_poll_timeout_seconds=30)
    handle = CoreweaveTaskHandle(operation_id="op-1", operations_group=group,
                                 client_aspects=aspects)

    with testbase.raises(ReadTimeout):
        handle.wait(aspects=aspects)

    assert group.calls == 1
    return


def test_wait_honours_allowed_connection_exceptions_of_the_caller():
    group = _FailingOperationsGroup(failures=[ReadTimeout("read")])
    construction_aspects = AspectsCoreweave(operation_poll_interval_seconds=0,
                                            operation_poll_timeout_seconds=30)
    caller_aspects = AspectsCoreweave(
        operation_poll_interval_seconds=0, operation_poll_timeout_seconds=30,
        allowed_connection_exceptions=(ReadTimeout,))
    handle = CoreweaveTaskHandle(operation_id="op-1", operations_group=group,
                                 client_aspects=construction_aspects)

    result = handle.wait(aspects=caller_aspects)

    assert group.calls == 2
    assert result.task_id == "op-1"
    return


def test_wait_with_no_allowed_failures_propagates_connect_timeout():
    group = _FailingOperationsGroup(failures=[ConnectTimeout("connect")])
    aspects = AspectsCoreweave(operation_poll_interval_seconds=0,
                               operation_poll_timeout_seconds=30,
                               allowed_connection_exceptions=(),
                               connection_exception_filter=None)
    handle = CoreweaveTaskHandle(operation_id="op-1", operations_group=group,
                                 client_aspects=aspects)

    with testbase.raises(ConnectTimeout):
        handle.wait(aspects=aspects)
    return
