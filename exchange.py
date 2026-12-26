"""Loss-aware bridge for contiguous 30fps linked AV cuts; optional official OTIO SDK."""
import argparse
import json
import math
import os
import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

from cutlab import ID, check, media_path, read, validate, write_new

MAX_BYTES = 4_000_000
FPS = 30
NS = "ai_edit_engine"


def sdk():
    try:
        import opentimelineio
        return opentimelineio
    except ImportError:
        raise ValueError("OTIO codec unavailable: install project-only opentimelineio==0.18.1") from None


def frame(t, context, require_rate=False):
    check(t is not None and t.rate > 0 and math.isfinite(t.value), f"{context}: invalid time")
    check(not require_rate or abs(t.rate - FPS) < 1e-8, f"{context}: only explicit 30fps media and trims supported")
    n = t.value * FPS / t.rate
    check(math.isfinite(n) and 0 <= n < 1080000 and abs(n - round(n)) < 1e-7, f"{context}: not on 30fps grid")
    return round(n)


def rng(t, context):
    check(t is not None, f"{context}: explicit source range required")
    return frame(t.start_time, context, True), frame(t.duration, context, True)


def metadata(obj, context, permitted=False):
    keys = set(obj.metadata)
    check(not keys or permitted and keys == {NS}, f"{context}: unsupported metadata ({', '.join(sorted(keys))})")
    return dict(obj.metadata.get(NS, {}))


def clean(obj, context, allow_range=False):
    check(not obj.effects and not obj.markers, f"{context}: effects, retimes or markers would be lost")
    check(obj.enabled and getattr(obj, "color", None) is None, f"{context}: muted/disabled or colored objects are unsupported")
    check(allow_range or obj.source_range is None, f"{context}: composition trims are unsupported")


def relative_input(reference, root):
    check(type(reference) is str and 0 < len(reference) < 2048, "invalid media reference")
    if os.name == "nt" and re.match(r"^[A-Za-z]:[\\/]", reference):
        p = Path(reference)
    else:
        url = urlsplit(reference)
        check(not url.netloc and not url.query and not url.fragment and url.scheme in ("", "file"),
              "only local media references supported; no network locations")
        q = unquote(url.path)
        check(not q.startswith(("//", "\\\\")) and "\0" not in q, "network or invalid media path")
        if os.name == "nt" and re.match(r"^/[A-Za-z]:/", q):
            q = q[1:]
        p = Path(q)
        check(not p.drive or not p.is_absolute() or url.scheme == "file", "invalid media reference")
        if url.scheme == "file":
            check(p.is_absolute(), "file URL must be absolute")
    if not p.is_absolute():
        check(not p.anchor and ".." not in p.parts, "relative media path must stay inside root")
        p = root / p
    rel = p.resolve().relative_to(root.resolve()).as_posix()
    media_path(root, rel)
    return rel


def emit_otio(t, root, out):
    o = sdk()
    validate(t)
    check(out.suffix.lower() == ".otio", "export needs a new .otio filename")
    source = o.opentime.RationalTime
    def tim(a, b):
        return o.opentime.TimeRange(source(a, FPS), source(b, FPS))
    tl = o.schema.Timeline(name=out.stem, global_start_time=source(0, FPS), metadata={NS: {"revision": t["revision"]}})
    for kind in (o.schema.TrackKind.Video, o.schema.TrackKind.Audio):
        tr = o.schema.Track(name="Picture" if kind == o.schema.TrackKind.Video else "Sync audio", kind=kind)
        for c in t["clips"]:
            p = media_path(root, c["asset"])
            media = o.schema.ExternalReference(target_url=p.as_uri(), available_range=tim(0, c["limit"]))
            tr.append(o.schema.Clip(name=p.name, media_reference=media,
                                    source_range=tim(c["start"], c["end"] - c["start"]),
                                    metadata={NS: {"clip_id": c["id"], "locked": c["locked"]}}))
        tl.tracks.append(tr)
    data = o.adapters.write_to_string(tl, "otio_json")
    with out.open("x", encoding="utf-8", newline="\n") as f:
        f.write(data)
    return {"tracks": 2, "clips_per_track": len(t["clips"]), "fps": FPS, "frames": sum(c["end"]-c["start"] for c in t["clips"])}


def load_otio(file, root):
    o = sdk()
    check(file.suffix.lower() == ".otio" and file.stat().st_size <= MAX_BYTES, "expected .otio JSON at most 4 MB; OTIOZ not supported")
    tl = o.adapters.read_from_string(file.read_text(encoding="utf-8-sig"), "otio_json")
    check(isinstance(tl, o.schema.Timeline), "expects a single OTIO Timeline")
    check(tl.global_start_time is None or frame(tl.global_start_time, "global start") == 0,
          "nonzero timeline timecode is unsupported")
    own = metadata(tl, "timeline", True)
    check(set(own) <= {"revision"}, "unknown timeline metadata")
    clean(tl.tracks, "timeline stack")
    metadata(tl.tracks, "timeline stack")
    tracks = list(tl.tracks)
    check(len(tracks) == 2 and all(isinstance(tr, o.schema.Track) for tr in tracks)
          and {tr.kind for tr in tracks} == {o.schema.TrackKind.Video, o.schema.TrackKind.Audio},
          "only one video and one identically cut sync audio track supported")
    cuts = {}
    for tr in tracks:
        metadata(tr, tr.name or tr.kind)
        clean(tr, tr.name or tr.kind)
        check(1 <= len(tr) <= 64, "one to 64 cuts required")
        clips = []
        for i, c in enumerate(tr, 1):
            ctx = f"{tr.kind} item {i}"
            check(isinstance(c, o.schema.Clip), f"{ctx}: gaps, transitions and nested tracks are unsupported")
            clean(c, ctx, True)
            tags = metadata(c, ctx, True)
            check(set(tags) <= {"clip_id", "locked"}, f"{ctx}: unsupported clip metadata")
            m = c.media_reference
            check(len(c.media_references()) == 1 and isinstance(m, o.schema.ExternalReference),
                  f"{ctx}: requires exactly one external file reference")
            metadata(m, ctx + " media reference")
            check(getattr(m, "available_image_bounds", None) is None, f"{ctx}: image bound changes unsupported")
            p = relative_input(m.target_url, root)
            origin, lim = rng(m.available_range, ctx + " media")
            start, duration = rng(c.source_range, ctx + " trim")
            check(origin == 0 and 0 < duration and start + duration <= lim, f"{ctx}: source range unavailable or starts at nonzero timecode")
            clips.append(dict(id=tags.get("clip_id", f"c{i}"), asset=p, start=start,
                              end=start+duration, limit=lim, locked=tags.get("locked", False)))
        cuts[tr.kind] = clips
    video = cuts[o.schema.TrackKind.Video]
    audio = cuts[o.schema.TrackKind.Audio]
    check(video == audio, "picture and audio must refer to the same sources, cuts and link metadata")
    return validate(dict(schema="cutlab-1", fps=FPS, clips=video, revision=own.get("revision", 0)))


def main():
    a = argparse.ArgumentParser(description=__doc__)
    sub = a.add_subparsers(dest="cmd", required=True)
    for command, fields in (("export", ("timeline", "root", "out")), ("import", ("otio", "root", "out")), ("inspect", ("otio", "root"))):
        p = sub.add_parser(command)
        for field in fields:
            p.add_argument(field, type=Path)
    x = a.parse_args()
    try:
        if x.cmd == "export":
            result = emit_otio(read(x.timeline), x.root, x.out)
        else:
            t = load_otio(x.otio, x.root)
            if x.cmd == "import":
                check(x.out.suffix.lower() == ".json", "import needs a new .json filename")
                write_new(x.out, t)
            result = {"revision":t["revision"], "fps":FPS, "segments":len(t["clips"]),
                      "frames":sum(c["end"]-c["start"] for c in t["clips"])}
        print(json.dumps(result, separators=(",", ":")))
        return 0
    except (ValueError, KeyError, RuntimeError, TypeError, OSError) as e:
        print(f"Refused: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

