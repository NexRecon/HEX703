"""Import a STIX bundle into OpenCTI and say what it did not take (#189).

pycti 7 logs an object OpenCTI rejects (a functional error) and then lists it as imported, and
drops an element its splitter finds incompatible without listing it at all. import_bundle()
watches each object's import_item call, so a caller can count and show what was not taken
instead of reporting success. Ids and types only: a value could be leak data.
"""

import json
import logging
import threading

log = logging.getLogger("hex_common.stix_import")
_LOCK = threading.Lock()  # import_item is swapped on the client for the length of one import


def import_bundle(api, bundle_json: str, update: bool = True) -> list[str]:
    """api.stix2.import_bundle_from_json(), then -> the ids of the objects OpenCTI rejected or
    pycti dropped, oldest first as sent; each import that loses objects is logged at ERROR."""
    stix2, failed = api.stix2, set()
    real = stix2.import_item

    def watched(item, *args, **kwargs):
        try:
            done = real(item, *args, **kwargs)
        except Exception:  # pycti retries or gives up; only the last attempt counts
            failed.add(item.get("id"))
            raise
        failed.discard(item.get("id"))
        return done

    with _LOCK:
        stix2.import_item = watched
        try:
            imported, refused = stix2.import_bundle_from_json(bundle_json, update=update)
        finally:
            del stix2.import_item  # back to pycti's own method
    taken = {i["id"] for i in imported} - failed
    sent = {o["id"]: o.get("type") for o in json.loads(bundle_json)["objects"]}
    lost = [i for i in sent if i not in taken]
    if lost:
        log.error("OpenCTI did not take %d of %d objects: %s", len(lost), len(sent),
                  ", ".join(f"{sent[i]} {i}" for i in lost[:20]))  # fmt: skip
    return lost
