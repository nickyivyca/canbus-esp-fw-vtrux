#!/usr/bin/env python3
"""Whether a /gen_inhibit page carries the CAN worker's values.

Since 2026-12-29 (spec 11, "A status reading is one snapshot", user, Q165) the worker makes the
page's copy. If it does not answer within 1 s, the page still answers: it says `worker_answered`
false and leaves out every value that would come from the copy. What is left names the image
(elf_sha256, boot_sha256), gives the copies' times, and has the chip's own uptime_ms and
reset_reason (user, Q177).

Such a page is not a reading of the device's state. A tool that takes a missing key as 0, "not
live" or "not latched" would record a state that nobody read. So a tool that reads state asks
here first, and treats such a page as one that was not read. A tool that reads only elf_sha256
needs nothing: the key is on every page.

    worker_answered(page)   False only for a page that says so. A page without the key is from
                            an image from before 2026-12-29: its values are all there.
    refuse(page)            the page, or raises NoAnswer (a ValueError)
    refuse_text(body)       the body, unchanged, or raises NoAnswer; a body that is not a page
                            is returned as it is, for the caller to judge

Test: test_page_answer.py. Gen-inhibit tester, 2026-12-29.
"""
import json

WHY = "the page says worker_answered false: the CAN worker made no copy within 1 s (spec 11)"


class NoAnswer(ValueError):
    """The page answered, the worker did not."""


def worker_answered(page):
    return not (isinstance(page, dict) and page.get("worker_answered") is False)


def refuse(page):
    if not worker_answered(page):
        raise NoAnswer(WHY)
    return page


def refuse_text(body):
    try:
        page, _ = json.JSONDecoder().raw_decode(body.lstrip())
    except ValueError:
        return body
    refuse(page)
    return body
