"""SES playground: prove the Amazon SES keys on their own, with the same two calls the product makes (GetSendQuota, SendEmail).

Standard-library Python only (3.10+). Not part of the product; nothing in the product imports it.

    python tools/ses-playground/ses.py check                 read-only: the keys, the region, the daily limit, sandbox or not, the sender
    python tools/ses-playground/ses.py regions               read-only: in which region SES is set up for these keys
    python tools/ses-playground/ses.py send                  one real test email from SES_FROM to SES_TO
    python tools/ses-playground/ses.py send --to me@x.com    ... to another address

Keys come from the environment, else from tools/ses-playground/.env next to this file (copy .env.example), or --env FILE.
Exactly these 5 are read: SES_REGION, SES_ACCESS_KEY_ID, SES_SECRET_ACCESS_KEY, SES_FROM, SES_TO. Secrets are never printed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from email.utils import parseaddr
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAMES = ("SES_REGION", "SES_ACCESS_KEY_ID", "SES_SECRET_ACCESS_KEY", "SES_FROM", "SES_TO")
USE_COLOR = sys.stdout.isatty()


def _c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if USE_COLOR else text


def ok(msg: str) -> None:
    print("  " + _c("32", "OK  ") + " " + msg)


def warn(msg: str) -> None:
    print("  " + _c("33", "WARN") + " " + msg)


def bad(msg: str, fix: str = "") -> None:
    print("  " + _c("31", "FAIL") + " " + msg)
    if fix:
        print("         " + fix)


def head(title: str) -> None:
    print("\n" + _c("1", title))


# ------------------------------------------------------------------------------------------------------------------ keys

def read_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        m = re.match(r"^\s*([A-Z][A-Z0-9_]*)=(.*)$", line)
        if not m:
            continue
        v = m.group(2).strip()
        v = "" if v.startswith("#") else re.sub(r"\s+#.*$", "", v)     # a note after the value is not part of it
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        out[m.group(1)] = v
    return out


class Keys:
    def __init__(self, env_file: Path):
        f = read_env_file(env_file)
        self.source = env_file
        v = {n: (os.environ.get(n) or f.get(n) or "").strip() for n in NAMES}
        self.region, self.key_id, self.secret = v["SES_REGION"], v["SES_ACCESS_KEY_ID"], v["SES_SECRET_ACCESS_KEY"]
        self.sender, self.to = v["SES_FROM"], v["SES_TO"]

    def missing(self, *names: str) -> list[str]:
        have = {"SES_REGION": self.region, "SES_ACCESS_KEY_ID": self.key_id, "SES_SECRET_ACCESS_KEY": self.secret,
                "SES_FROM": self.sender, "SES_TO": self.to}
        return [n for n in names if not have[n]]


# ---------------------------------------------------------------------------------------------- AWS Signature Version 4

def _sign(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def aws_call(keys: Keys, method: str, host: str, path: str, *, query: dict[str, str] | None = None, form: dict[str, str] | None = None,
             body_json: dict | None = None) -> tuple[int, str]:
    """One signed request to an SES endpoint (service name `ses`). Returns (status, body text)."""
    now = dt.datetime.now(dt.timezone.utc)
    amz_date, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    if form is not None:
        body, ctype = urllib.parse.urlencode(form).encode(), "application/x-www-form-urlencoded; charset=utf-8"
    elif body_json is not None:
        body, ctype = json.dumps(body_json).encode(), "application/json"
    else:
        body, ctype = b"", ""
    qs = "&".join(f"{urllib.parse.quote(k, safe='-_.~')}={urllib.parse.quote(v, safe='-_.~')}" for k, v in sorted((query or {}).items()))
    headers = {"host": host, "x-amz-date": amz_date}
    if ctype:
        headers["content-type"] = ctype
    signed = ";".join(sorted(headers))
    canonical = "\n".join([method, urllib.parse.quote(path, safe="/-_.~"), qs,
                           "".join(f"{k}:{headers[k]}\n" for k in sorted(headers)), signed, hashlib.sha256(body).hexdigest()])
    scope = f"{day}/{keys.region}/ses/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    k = _sign(_sign(_sign(_sign(("AWS4" + keys.secret).encode(), day), keys.region), "ses"), "aws4_request")
    signature = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
    req_headers = {k2: v2 for k2, v2 in headers.items() if k2 != "host"}
    req_headers["Authorization"] = f"AWS4-HMAC-SHA256 Credential={keys.key_id}/{scope}, SignedHeaders={signed}, Signature={signature}"
    url = f"https://{host}{path}" + (f"?{qs}" if qs else "")
    req = urllib.request.Request(url, data=body if method != "GET" else None, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def classic(keys: Keys, action: str, **params: str) -> tuple[int, str]:
    """The classic SES API the product uses (boto3 client "ses")."""
    return aws_call(keys, "POST", f"email.{keys.region}.amazonaws.com", "/", form={"Action": action, "Version": "2010-12-01", **params})


def v2(keys: Keys, method: str, path: str) -> tuple[int, str]:
    return aws_call(keys, method, f"email.{keys.region}.amazonaws.com", path)


def xml_value(body: str, tag: str) -> str:
    m = re.search(rf"<{tag}>(.*?)</{tag}>", body, re.S)
    return m.group(1).strip() if m else ""


def aws_error(body: str) -> tuple[str, str]:
    code = xml_value(body, "Code")
    msg = xml_value(body, "Message")
    if not code:
        try:
            j = json.loads(body)
            code, msg = str(j.get("__type") or j.get("code") or ""), str(j.get("message") or j.get("Message") or "")
        except ValueError:
            pass
    return code.split("#")[-1], msg


HINTS = {
    "InvalidClientTokenId": "SES_ACCESS_KEY_ID is wrong, deleted or inactive (IAM > Users > Security credentials)",
    "SignatureDoesNotMatch": "SES_SECRET_ACCESS_KEY does not belong to SES_ACCESS_KEY_ID (copy it again: a secret is shown only once)",
    "AccessDenied": "the key's IAM user lacks this permission: give it ses:GetSendQuota and ses:SendEmail",
    "AccessDeniedException": "the key's IAM user lacks this permission: give it ses:GetSendQuota and ses:SendEmail",
    "MessageRejected": "SES refused the mail: see the message (an unverified sender, or a recipient not verified while in the sandbox)",
    "MailFromDomainNotVerified": "the sender's domain is not verified in this region",
}


def explain_fail(what: str, status: int, body: str) -> None:
    code, msg = aws_error(body)
    bad(f"{what}: HTTP {status} {code}: {msg[:200]}", HINTS.get(code, ""))


# ---------------------------------------------------------------------------------------------------------------- check

def check(keys: Keys) -> int:
    print(f"SES key check  (keys from {'environment / ' if any(os.environ.get(n) for n in NAMES) else ''}{keys.source})")
    gone = keys.missing("SES_REGION", "SES_ACCESS_KEY_ID", "SES_SECRET_ACCESS_KEY")
    if gone:
        bad("missing: " + ", ".join(gone), f"put them in {keys.source} (or the environment) and run this again")
        return 1
    if not re.fullmatch(r"[a-z]{2}(-gov)?-[a-z]+-\d", keys.region):
        bad(f"SES_REGION {keys.region!r} does not look like a region", "e.g. ap-south-1 (Mumbai): the region where your sender is verified")
        return 1
    if not re.fullmatch(r"(AKIA|ASIA)[A-Z0-9]{16}", keys.key_id):
        warn("SES_ACCESS_KEY_ID does not look like an AWS access key id (AKIA... and 20 characters); trying anyway")
    failed = False

    head(f"1. The keys and the region ({keys.region}): GetSendQuota, the same call the product starts with")
    try:
        status, body = classic(keys, "GetSendQuota")
    except OSError as e:
        bad(f"could not reach SES: {e}", f"check this machine's internet access to email.{keys.region}.amazonaws.com")
        return 1
    if status != 200:
        explain_fail("GetSendQuota", status, body)
        return 1
    limit, rate, sent = (float(xml_value(body, t) or 0) for t in ("Max24HourSend", "MaxSendRate", "SentLast24Hours"))
    ok(f"the keys work in {keys.region}: up to {int(limit)} mails a day, {rate:g} a second; {int(sent)} sent in the last 24 hours")

    head("2. Sandbox or production")
    status, body = v2(keys, "GET", "/v2/email/account")
    if status == 200:
        acc = json.loads(body)
        if acc.get("ProductionAccessEnabled"):
            ok("production access: you can mail any address")
        else:
            warn("SANDBOX: SES delivers only to addresses you verified yourself. Ask for production access: SES console > Account dashboard")
        if acc.get("SendingEnabled") is False:
            bad("sending is PAUSED on this account (SES console > Account dashboard)")
            failed = True
    else:
        code, _ = aws_error(body)
        if limit <= 200:
            warn(f"probably the SANDBOX (a limit of {int(limit)} a day is the sandbox's); could not ask directly ({code or status}: "
                 "the key has no ses:GetAccount, which the product does not need)")
        else:
            ok(f"production (a limit of {int(limit)} a day)")

    head("3. The sender and the recipient (SES_FROM, SES_TO)")
    if not keys.sender:
        bad("SES_FROM is empty", "set the address mail comes from: it must be verified in SES (the address, or its domain)")
        failed = True
    if not keys.to:
        warn("SES_TO is empty: set where the test mail goes (in the sandbox it must be verified too)")
    for label, raw in (("SES_FROM", keys.sender), ("SES_TO", keys.to)):
        if not raw:
            continue
        addr = parseaddr(raw)[1]
        if "@" not in addr:
            bad(f"{label} {raw!r} is not an email address")
            failed = True
            continue
        domain = addr.split("@", 1)[1]
        status, body = classic(keys, "GetIdentityVerificationAttributes", **{"Identities.member.1": addr, "Identities.member.2": domain})
        if status != 200:
            code, _ = aws_error(body)
            warn(f"{label}: could not check verification ({code or status}: the key has no ses:GetIdentityVerificationAttributes, "
                 "which the product does not need). `send` will tell")
            continue
        states = dict(re.findall(r"<key>(.*?)</key>\s*<value>.*?<VerificationStatus>(.*?)</VerificationStatus>", body, re.S))
        a, d = states.get(addr), states.get(domain)
        if a == "Success" or d == "Success":
            ok(f"{label} {addr}: verified ({'the address' if a == 'Success' else 'its domain ' + domain})")
        elif label == "SES_FROM":
            bad(f"SES_FROM {addr}: not verified in {keys.region} (address: {a or 'not added'}, domain {domain}: {d or 'not added'})",
                "SES console > Identities > Create identity, in THIS region; then click the link SES mails you (or add the DNS records)")
            failed = True
        else:
            warn(f"SES_TO {addr}: not verified (fine in production; in the sandbox SES refuses to mail it)")

    print("\n" + (_c("31", "Something needs fixing (above).") if failed else _c("32", "SES is ready. Next: python tools/ses-playground/ses.py send")))
    return 1 if failed else 0


# -------------------------------------------------------------------------------------------------------------- regions

SES_REGIONS = ("ap-south-1", "ap-south-2", "ap-southeast-1", "ap-southeast-2", "ap-southeast-3", "ap-northeast-1", "ap-northeast-2",
               "ap-northeast-3", "me-south-1", "me-central-1", "il-central-1", "af-south-1", "eu-west-1", "eu-west-2", "eu-west-3",
               "eu-central-1", "eu-central-2", "eu-north-1", "eu-south-1", "ca-central-1", "sa-east-1", "us-east-1", "us-east-2",
               "us-west-1", "us-west-2")


def regions(keys: Keys) -> int:
    """SES is separate in every region (identities, sandbox, limits); the keys are not. Shows, per region, what is set up there."""
    gone = keys.missing("SES_ACCESS_KEY_ID", "SES_SECRET_ACCESS_KEY")
    if gone:
        bad("missing: " + ", ".join(gone), f"put them in {keys.source}")
        return 1
    print("Where is SES set up for these keys? (read-only; the keys work in every region, SES does not)\n")
    found = []
    for r in SES_REGIONS:
        keys.region = r
        try:
            status, body = classic(keys, "GetSendQuota")
        except OSError:
            print(f"  {r:16} not reachable")
            continue
        if status != 200:
            code, _ = aws_error(body)
            print(f"  {r:16} {code or status}")
            continue
        limit, sent = int(float(xml_value(body, "Max24HourSend") or 0)), int(float(xml_value(body, "SentLast24Hours") or 0))
        mode = "sandbox" if limit <= 200 else "PRODUCTION"
        s2, b2 = classic(keys, "ListIdentities", MaxItems="50")
        if s2 == 200:
            ids = re.findall(r"<member>(.*?)</member>", b2)
            verified = []
            if ids:
                params = {f"Identities.member.{i + 1}": x for i, x in enumerate(ids)}
                s3, b3 = classic(keys, "GetIdentityVerificationAttributes", **params)
                if s3 == 200:
                    states = dict(re.findall(r"<key>(.*?)</key>\s*<value>.*?<VerificationStatus>(.*?)</VerificationStatus>", b3, re.S))
                    verified = [x for x in ids if states.get(x) == "Success"]
            what = (f"verified: {', '.join(verified)}" if verified else "no verified identity") + \
                   (f"  (also pending: {', '.join(x for x in ids if x not in verified)})" if len(ids) > len(verified) else "")
        else:
            what = "identities: cannot list (the key has no ses:ListIdentities)"
        line = f"  {r:16} {mode:10} limit {limit}/day, sent {sent} in 24h   {what}"
        if mode == "PRODUCTION" or sent or (s2 == 200 and ids):
            found.append(r)
            print(_c("32", line))
        else:
            print(line)
    print("\n" + (f"Set up in: {', '.join(found)}. Put that region in SES_REGION." if found else
                  "Nothing set up in any region yet: pick ap-south-1 (Mumbai), verify your sender there, and use SES_REGION=ap-south-1."))
    return 0


# ----------------------------------------------------------------------------------------------------------------- send

def send(keys: Keys, to: str) -> int:
    gone = keys.missing("SES_REGION", "SES_ACCESS_KEY_ID", "SES_SECRET_ACCESS_KEY", "SES_FROM")
    if gone or not to:
        bad("missing: " + ", ".join(gone + ([] if to else ["SES_TO (or --to)"])), f"put them in {keys.source}")
        return 1
    when = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    params = {"Source": keys.sender, "Destination.ToAddresses.member.1": to,
              "Message.Subject.Data": f"ChatDeal SES test {when}", "Message.Subject.Charset": "UTF-8",
              "Message.Body.Text.Data": f"This is a test from the SES playground at {when}. Founder alerts will arrive like this.",
              "Message.Body.Text.Charset": "UTF-8"}
    print(f"Sending one test email through SES {keys.region} to {to} ...")
    try:
        status, body = classic(keys, "SendEmail", **params)
    except OSError as e:
        bad(f"could not reach SES: {e}")
        return 1
    if status != 200:
        explain_fail("SendEmail", status, body)
        return 1
    ok(f"SES accepted it, message id {xml_value(body, 'MessageId')}. Check the inbox (and spam) of {to}")
    return 0


# -------------------------------------------------------------------------------------------------------------- selftest

def selftest() -> int:
    """Offline: the signature against AWS's own published example (Signature Version 4 test suite: get-vanilla)."""
    class K:
        region, key_id, secret = "us-east-1", "AKIDEXAMPLE", "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY"
    day, amz_date = "20150830", "20150830T123600Z"
    canonical = "GET\n/\n\nhost:example.amazonaws.com\nx-amz-date:20150830T123600Z\n\nhost;x-amz-date\n" + hashlib.sha256(b"").hexdigest()
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, f"{day}/us-east-1/service/aws4_request", hashlib.sha256(canonical.encode()).hexdigest()])
    k = _sign(_sign(_sign(_sign(("AWS4" + K.secret).encode(), day), "us-east-1"), "service"), "aws4_request")
    got = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
    want = "5fa00fa31553b73ebf1942676e86291e8372ff2a2260956d9b8aae1d763fbf31"
    (ok if got == want else bad)(f"Signature Version 4 matches AWS's published example: {got == want}")
    env = HERE / "selftest.env"
    env.write_text('SES_REGION=ap-south-1   # note\nSES_FROM=""   # empty\nSES_TO=a@b.c\n', encoding="utf-8")
    f = read_env_file(env)
    env.unlink()
    parsed = f == {"SES_REGION": "ap-south-1", "SES_FROM": "", "SES_TO": "a@b.c"}
    (ok if parsed else bad)(f"settings file: notes and empty values read correctly: {parsed}")
    return 0 if got == want and parsed else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="SES playground: test the Amazon SES keys")
    p.add_argument("--env", default=str(HERE / ".env"), help="settings file (default: .env next to this file)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    sub.add_parser("regions")
    s = sub.add_parser("send")
    s.add_argument("--to", help="recipient (default: SES_TO)")
    sub.add_parser("selftest")
    a = p.parse_args(argv)
    if a.cmd == "selftest":
        return selftest()
    keys = Keys(Path(a.env))
    if a.cmd == "check":
        return check(keys)
    if a.cmd == "regions":
        return regions(keys)
    return send(keys, a.to or keys.to)


if __name__ == "__main__":
    sys.exit(main())
