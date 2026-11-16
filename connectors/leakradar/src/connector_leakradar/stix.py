"""LeakRadar items -> STIX 2.1, one Report per finding. Ported from hex-platform
pipeline/app/normalizers/leakradar.py (D8).

Ids are deterministic (pycti generate_id for SDOs, stix2 content ids for observables), so
importing the same item again updates the same objects instead of adding new ones.

Two item shapes:
  credential (stealer_logs, combolist, databases, dark_web): url, username, is_email, ...
  raw file hit (raw_files): container_id, entry_path, seq; it names no asset of ours, so
    the run's monitored value is the only indicator and must be passed in.

A password is never mapped: only whether the record is unlocked.
No Indicator objects: the observables are our own assets, not something to detect.
"""

import ipaddress

import pycti
import stix2

AUTHOR = stix2.Identity(
    id=pycti.Identity.generate_id("LeakRadar", "organization"),
    name="LeakRadar",
    identity_class="organization",
)


class ShapeError(ValueError):
    """An item that maps to nothing: the API shape changed or the asset is unknown.
    Raised so the run is reported, never silently dropped."""


def observable(value: str):
    """Our monitored value typed by looking at it (LeakRadar types IPs as raw)."""
    value = value.strip()
    if "@" in value:
        return stix2.EmailAddress(value=value)
    try:
        ip = ipaddress.ip_address(value.split("/", 1)[0])
    except ValueError:
        return stix2.DomainName(value=value.lower())
    return (stix2.IPv4Address if ip.version == 4 else stix2.IPv6Address)(value=value)


def _host(url: str) -> str:
    return url.split("//")[-1].split("/")[0].split("?")[0].split("@")[-1].split(":")[0].lower()


def _report(name: str, published: str, description: str, objects: list, labels: list):
    return stix2.Report(
        id=pycti.Report.generate_id(name, published),
        name=name,
        published=published,
        description=description,
        report_types=["threat-report"],
        labels=labels,
        confidence=70 if "locked" in labels else 85,
        created_by_ref=AUTHOR.id,
        object_refs=[o.id for o in objects],
        allow_custom=True,
    )


def raw_file(item: dict, run: dict, value: str) -> list:
    if not value:
        raise ShapeError(f"raw_files item of run {run.get('id')} has no monitored value")
    path = str(item.get("entry_path") or "").replace("\\", "/").strip("/")
    file_name = path.rsplit("/", 1)[-1]
    objects = [observable(value)] + ([stix2.File(name=file_name)] if file_name else [])
    name = (
        f"{value} found in leaked file {file_name or 'unnamed'} "
        f"(container {item.get('container_id')}, block {item.get('seq')})"
    )
    description = (
        f"The monitored value '{value}' appears in a leaked file. Path in the "
        f"archive: {path}. Block {item.get('seq')} (a chunk of the file, not a "
        "line). Locked: no point was spent and no content was read."
    )
    published = item.get("ingested_at") or run["sent_at"]
    labels = ["leakradar", "dataset:raw_files", "locked"]
    return [AUTHOR, *objects, _report(name, published, description, objects, labels)]


def credential(item: dict, run: dict) -> list:
    url, username = item.get("url") or "", item.get("username") or ""
    if not url and not username:
        raise ShapeError(f"credential item of run {run.get('id')} has neither url nor username")
    objects = []
    if url:
        objects.append(stix2.URL(value=url))
        if _host(url):
            objects.append(observable(_host(url)))
    if username:
        objects.append(
            stix2.EmailAddress(value=username)
            if item.get("is_email")
            else stix2.UserAccount(account_login=username)
        )
    unlocked = bool(item.get("unlocked"))
    dataset = run.get("dataset") or item.get("dataset") or "stealer_logs"
    category = item.get("category") or ""
    subject = username or item.get("username_masked") or _host(url)
    name = f"Credential leak: {subject} (LeakRadar {item.get('id')})"
    description = " ".join(
        filter(
            None,
            [
                f"Dataset: {dataset}.",
                f"Category: {category}." if category else "",
                f"Credential opens: {url}" if url else "",
                "Unlocked." if unlocked else "Locked: the password has not been retrieved.",
            ],
        )
    )
    labels = ["leakradar", f"dataset:{dataset}", "unlocked" if unlocked else "locked"]
    labels += [f"category:{category}"] if category else []
    published = item.get("added_at") or run["sent_at"]
    return [AUTHOR, *objects, _report(name, published, description, objects, labels)]


def item_objects(item: dict, run: dict, value: str) -> list:
    """STIX objects for one run item; `value` is the run's monitored value."""
    if (run.get("dataset") or item.get("dataset")) == "raw_files" or item.get("item_type") == "raw":
        return raw_file(item, run, value)
    return credential(item, run)


def bundle(objects: list) -> stix2.Bundle:
    """Deduplicated by id: AUTHOR and repeated observables appear once."""
    return stix2.Bundle(objects=list({o.id: o for o in objects}.values()), allow_custom=True)
