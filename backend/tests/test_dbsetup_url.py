"""ADR 0072: the migration needs only the server's main URL, and always sets up from it; an app_ login is refused, never used half-way."""
from __future__ import annotations

import pytest

from salesai.dbsetup import ensure, is_main_login


def test_only_the_main_login_is_accepted():
    assert is_main_login("postgresql://postgres:pw@host:5432/postgres")
    assert not is_main_login("postgresql://app_owner:pw@host:5432/salesai")


@pytest.mark.parametrize("url", ["", "postgresql://app_owner:pw@host:5432/salesai"])
def test_an_empty_or_app_login_url_says_what_to_put_there(url):
    with pytest.raises(RuntimeError, match="MIGRATION_DATABASE_URL"):
        ensure(url)
