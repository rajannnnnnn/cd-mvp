"""S3 for pictures (ADR 0064): the bucket name and keys are enough; the region is optional."""
from __future__ import annotations

import sys
import types

from salesai.config import Settings
from salesai.media import MediaStore


BASE = {"database_url": "postgresql://u@h/d", "system_database_url": "postgresql://s@h/d", "pricing_database_url": "postgresql://p@h/d",
        "console_database_url": "postgresql://c@h/d", "migration_database_url": "postgresql://o@h/d", "jwt_secret": "j" * 40,
        "otp_secret": "o" * 40, "master_key": "QUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUE=", "meta_app_secret": "m" * 32, "meta_verify_token": "v" * 32, "llm_provider": "local"}


def _s(**kw) -> Settings:
    return Settings(**BASE, media_storage="s3", s3_bucket="chatdeal-pictures", s3_access_key_id="AKIA-test", s3_secret_access_key="secret", **kw)


def test_s3_without_a_region_is_accepted():
    assert _s().s3_region == ""


def test_a_region_that_is_set_is_used_as_is():
    assert MediaStore(_s(s3_region="ap-south-1"))._region() == "ap-south-1"


def test_an_s3_compatible_store_uses_auto():
    assert MediaStore(_s(s3_endpoint_url="https://acct.r2.cloudflarestorage.com"))._region() == "auto"


def test_on_aws_the_bucket_is_asked_for_its_region_with_the_same_keys(monkeypatch):
    seen = {}

    class Client:
        def get_bucket_location(self, Bucket):
            seen["bucket"] = Bucket
            return {"LocationConstraint": "ap-south-1"}

    def client(name, **kw):
        seen.update(kw)
        return Client()

    monkeypatch.setitem(sys.modules, "boto3", types.SimpleNamespace(client=client))
    assert MediaStore(_s())._region() == "ap-south-1"
    assert seen["bucket"] == "chatdeal-pictures" and seen["aws_access_key_id"] == "AKIA-test"
