"""The quotas of the SDK against the public page of the BnF, as it is today: one request,
to api.bnf.fr and not to the gateway. It fails when the BnF changes a quota."""

from __future__ import annotations

import httpx
import pytest
from quota_page import page_text, read_quotas

from gallica import quotas
from gallica.transport import USER_AGENT

pytestmark = pytest.mark.live


def test_the_published_quotas_have_not_changed() -> None:
    headers = {"User-Agent": USER_AGENT}
    response = httpx.get(
        quotas.QUOTAS_SOURCE, headers=headers, timeout=60, follow_redirects=True
    ).raise_for_status()
    requests, image_bytes = read_quotas(page_text(response.text))
    assert requests == dict(quotas.PUBLISHED_REQUESTS_PER_MINUTE)
    assert image_bytes == quotas.PUBLISHED_IIIF_IMAGE_BYTES_PER_MINUTE
