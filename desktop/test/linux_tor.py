# Test script for `quicksilver.py --test`: a Tor window must reach the Tor network, a normal window must not.
import json, os


def run(app):
    out = {}
    normal = app.new_window()
    yield ("load", normal.current, "https://check.torproject.org/api/ip", 30)
    out["normalWindowCheck"] = yield ("eval", normal.current, "return document.body.innerText")
    w = app.new_window(tor=True)
    for _ in range(960):
        if app.tor.ready or app.tor.proc is None or app.tor.proc.poll() is not None:
            break
        yield ("sleep", 0.25)
    out["torReady"], out["torStatus"] = app.tor.ready, app.tor.status
    if app.tor.ready:
        yield ("load", w.current, "https://check.torproject.org/api/ip", 60)
        out["torCheck"] = yield ("eval", w.current, "return document.body.innerText")
        out["torWindowWebRTC"] = yield ("eval", w.current, "return typeof RTCPeerConnection")
        yield ("load", w.current, "https://check.torproject.org/", 60)
        yield ("shot", w, os.path.join(os.environ["QS_OUT"], "linux-tor.png"))
    with open(os.path.join(os.environ["QS_OUT"], "results.json"), "w") as f:
        json.dump(out, f, indent=2)
    app.tor.stop()
    app.quit()
