"""
    .. module:: groupsupport
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Shared helpers used by the CoreWeave api-group classes —
        JSON decoding and transparent paging-cursor traversal.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2026, Code Craft AI LLC"
__credits__ = []


from typing import Any, Callable, Dict, List

import os

from requests import Response

from ccai.restclient.coreweave.exceptions.coreweaveerrors import CoreweaveError


# The number of body characters quoted in an error for an undecodable body.
BODY_EXCERPT_LENGTH = 200


def _body_error(*, response: Response, problem: str) -> CoreweaveError:
    """
        Build the :class:`CoreweaveError` raised for a success response whose
        body is not a JSON object.

        :param response: The offending :class:`Response`.
        :param problem: A short description of what is wrong with the body.

        :returns: The error to raise.
    """
    err_msg_lines = ["The CoreWeave API returned a success status with an "
                     "unusable body."]
    err_msg_lines.append("PROBLEM: {}".format(problem))
    err_msg_lines.append("STATUS: {}".format(response.status_code))
    err_msg_lines.append("URL: {}".format(getattr(response, "url", "")))
    err_msg_lines.append("BODY: {}".format(
        response.text[:BODY_EXCERPT_LENGTH]))
    err_msg = os.linesep.join(err_msg_lines)
    rtnval = CoreweaveError(err_msg)
    return rtnval


def safe_json(*, response: Response) -> Dict[str, Any]:
    """
        Parse a response body as a JSON object.

        An empty body (``204 No Content`` or a zero-length answer) decodes to
        an empty dict. A non-empty body that is not JSON, or JSON that is not
        an object, is an error: reading it as ``{}`` would make a list look
        empty and an idempotent create look absent.

        :param response: The :class:`Response` to parse.

        :returns: The decoded object, or an empty dict for an empty body.

        :raises: :class:`CoreweaveError` when the body is not a JSON object.
    """
    content = response.content
    if response.status_code == 204 or content is None or len(content.strip()) == 0:
        rtnval: Dict[str, Any] = {}
        return rtnval

    try:
        payload = response.json()
    except ValueError as xcpt:
        raise _body_error(response=response,
                          problem="the body is not JSON") from xcpt

    if not isinstance(payload, dict):
        raise _body_error(response=response,
                          problem="the body is JSON but not an object "
                                  "({})".format(type(payload).__name__))

    rtnval = payload
    return rtnval


def collect_paged_items(*, fetch_page: Callable[[Dict[str, str]], Dict[str, Any]],
                        items_key: str = "items") -> List[Dict[str, Any]]:
    """
        Traverse every page of a paged CoreWeave list endpoint and return the
        concatenated union of items.

        The traversal follows the ``next_cursor`` field returned in each page
        payload until the field is absent or empty. The result is a single
        concatenated list, in page order, with no item dropped or duplicated.

        :param fetch_page: A callable that, given a query-parameter dict,
            issues one page request and returns the decoded page payload.
            The first call receives an empty dict; subsequent calls receive
            ``{"cursor": <token>}``.
        :param items_key: The payload key holding the per-page item list.

        :returns: The concatenated list of item dicts across all pages.

        :raises: :class:`CoreweaveError` when the server repeats a cursor, so
            a cyclic listing is reported instead of silently truncated.
    """
    collected: List[Dict[str, Any]] = []
    query_params: Dict[str, str] = {}
    seen_cursors = set()

    while True:
        page = fetch_page(query_params)

        page_items = page.get(items_key, None)
        if page_items is not None:
            for item in page_items:
                collected.append(item)

        next_cursor = page.get("next_cursor", None)

        if next_cursor is None:
            break

        if len(next_cursor) == 0:
            break

        if next_cursor in seen_cursors:
            # A server returning a cyclic cursor would loop forever; stopping
            # quietly would hand back a partial listing as if it were whole.
            err_msg_lines = ["A CoreWeave list endpoint repeated a paging "
                             "cursor."]
            err_msg_lines.append("CURSOR: {}".format(next_cursor))
            err_msg_lines.append("ITEMS COLLECTED: {}".format(len(collected)))
            err_msg = os.linesep.join(err_msg_lines)
            raise CoreweaveError(err_msg)

        seen_cursors.add(next_cursor)
        query_params = {"cursor": next_cursor}

    rtnval = collected
    return rtnval


__all__ = ["safe_json", "collect_paged_items"]
