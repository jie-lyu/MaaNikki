"""The probe's recognition (refactor stage 9, moved verbatim from scripts/android/probe.py, which re-exports every
name): Recognizer (resource/, and resource_android/ for the Android layer, in one Tasker bound to a controller, with
the agent's custom recognitions; CPU inference with cpu=True or MAANIKKI_PROBE_CPU=1, else MaaFramework's default
device), the judged results, agent_recognitions, read_frame, frame_controller (a controller that shows saved frames),
destroy_native with NATIVE_DESTROYED, and recognition_nodes. Used by probe.py and replay.py (replay's one recognizer
per replay and its limits stay in replay.py). Imports nothing from probe.py, replay.py or runner.py."""
from __future__ import annotations

import dataclasses
import json
import os
import re
import sys
from pathlib import Path

from tool_runtime import AGENT, ANDROID_RESOURCE, FRAME, RESOURCE, JudgeFailed, ProbeError, native_log_off


# ---------------------------------------------------------------- recognition


class Recognizer:
    """resource/ loaded into a Tasker bound to `controller`, with the agent's custom recognitions.

    Nodes are judged with Context.run_recognition inside a probe action, which reports misses as
    well as hits (a task whose entry misses records no node at all). All nodes of one call share
    one capture.
    """

    ENTRY = "AndroidProbe_Recognize"
    ACTION = "android_probe.recognize"

    CPU_ENV = "MAANIKKI_PROBE_CPU"  # "1": CPU inference for a recognizer built without cpu= (tools started by tests)

    def __init__(self, controller, *, android_layer: bool = False, cpu: bool | None = None):
        # cpu: run recognition on the CPU (resource.use_cpu(), upstream's choice for its offline checks); the tests ask
        # for it so a CI runner's virtual GPU is never used. None: the MAANIKKI_PROBE_CPU environment variable, else
        # MaaFramework's default device, which device surveys and the saved old-versus-new evidence were taken on.
        if cpu is None:
            cpu = os.environ.get(self.CPU_ENV) == "1"
        self.tasker = self.resource = self._action = None
        try:
            self._build(controller, android_layer, cpu)
        except BaseException:
            self.release()  # a half-built recognizer: the tasker, then the resource (the controller is the caller's)
            raise

    def _build(self, controller, android_layer: bool, cpu: bool = False) -> None:
        from maa.custom_action import CustomAction
        from maa.resource import Resource
        from maa.tasker import Tasker

        native_log_off(Tasker)  # every recognizer: probe on the device, replay and the tools over saved frames
        self.resource = Resource()
        if cpu:
            self.resource.use_cpu()  # before the bundles load their OCR models
        # Both layers are loaded before the first recognition, as the client does for nikki_android.
        for bundle in (RESOURCE, ANDROID_RESOURCE) if android_layer else (RESOURCE,):
            if not self.resource.post_bundle(bundle).wait().succeeded:
                raise ProbeError(f"could not load {bundle}")
        for name, recognition in agent_recognitions().items():
            if not self.resource.register_custom_recognition(name, recognition):
                raise ProbeError(f"could not register {name}")
        recognizer = self

        class Recognize(CustomAction):
            def run(self, context, argv):
                # Caught here: an exception leaving the callback is printed whole (message included) by the binding.
                try:
                    recognizer._results = recognizer._judge(context)
                except BaseException as error:  # noqa: BLE001 - the type only; the caller raises it (_raise_failure)
                    recognizer._results, recognizer._failure = None, type(error)
                    return CustomAction.RunResult(success=False)
                return CustomAction.RunResult(success=True)

        self._action = Recognize()
        if not self.resource.register_custom_action(self.ACTION, self._action):
            raise ProbeError("could not register the probe action")
        self.tasker = Tasker()
        if not self.tasker.bind(self.resource, controller):
            raise ProbeError("could not bind the tasker")
        self.controller = controller
        self._request: tuple[list[str], bool, dict] = ([], False, {})
        self._results: list[dict] | None = None
        self._failure: type | None = None  # the judge's exception type when it raised in the probe action
        self.last_frame = None

    def node(self, name: str) -> dict:
        data = self.resource.get_node_data(name)
        if data is None:
            raise ProbeError(f"no pipeline node {name!r}")
        return data

    def _judge(self, context) -> list[dict]:
        if callable(self._request):  # a function of one frame: it gets recognize(node, override=None) on it
            job = context.tasker.controller.post_screencap().wait()
            if not job.succeeded:
                raise ProbeError("capture failed")
            image = self.last_frame = job.get()

            def recognize(name, override=None, image=None, frame=image):  # image: one made from the frame instead
                return context.run_recognition(name, frame if image is None else image,
                                               {name: override} if override else None)
            return [self._request(recognize)]  # wrapped: None is a valid answer
        names, any_roi, adhoc = self._request
        job = context.tasker.controller.post_screencap().wait()
        if not job.succeeded:
            return [{"node": name, "hit": False, "error": "capture failed"} for name in names]
        image = job.get()
        self.last_frame = image
        results = []
        for name in names:
            if name in adhoc:  # a probe-only node defined by its override, e.g. the mobile HUD check
                results.append(judged(name, context.run_recognition(name, image, {name: adhoc[name]})))
                continue
            result = judged(name, context.run_recognition(name, image))
            if any_roi and not result["hit"]:
                override = full_roi_override(self.node(name), image.shape[1], image.shape[0])
                if override:
                    widened = judged(name, context.run_recognition(name, image, {name: override}))
                    result.update(widened_hit=widened["hit"], widened_box=widened["box"],
                                  widened_detail=widened["detail"])
                else:
                    result["widened_hit"] = None  # And/Or/DirectHit: nothing to widen
            results.append(result)
        return results

    def run_many(self, names: list[str], *, any_roi: bool = False, adhoc: dict | None = None) -> list[dict]:
        adhoc = adhoc or {}
        for name in names:
            if name not in adhoc:
                self.node(name)
        self._request, self._results, self._failure = (list(names), any_roi, adhoc), None, None
        override = {self.ENTRY: {"recognition": "DirectHit", "action": "Custom", "custom_action": self.ACTION,
                                 "next": [], "pre_delay": 0, "post_delay": 0}}
        self.tasker.post_task(self.ENTRY, override).wait()
        self._raise_failure()
        if self._results is None:
            raise ProbeError("the probe action did not run")
        return self._results

    def on_one_frame(self, function):
        """``function(recognize)`` evaluated on one capture, inside the probe action."""
        self._request, self._results, self._failure = function, None, None
        override = {self.ENTRY: {"recognition": "DirectHit", "action": "Custom", "custom_action": self.ACTION,
                                 "next": [], "pre_delay": 0, "post_delay": 0}}
        self.tasker.post_task(self.ENTRY, override).wait()
        self._raise_failure()
        if self._results is None:
            raise ProbeError("the probe action did not run")
        return self._results[0]

    def _raise_failure(self) -> None:
        """Raise what the judge raised in the probe action, without its message: JudgeFailed (the type's name) for
        an Exception, a bare instance of the type otherwise (KeyboardInterrupt, SystemExit)."""
        kind, self._failure = self._failure, None
        if kind is None:
            return
        if not issubclass(kind, Exception):
            try:
                bare = kind()
            except Exception:  # noqa: BLE001 - a type that needs arguments: reported by name as below
                bare = None
            if bare is not None:
                raise bare
        raise JudgeFailed(kind.__name__)

    def run(self, name: str, *, any_roi: bool = False) -> dict:
        return self.run_many([name], any_roi=any_roi)[0]

    def release(self) -> None:
        """Free the tasker and the resource (OCR models, templates: about 100 MB once OCR ran) now. The controller
        is the caller's. The object is unusable afterwards; a second call does nothing."""
        tasker, resource = getattr(self, "tasker", None), getattr(self, "resource", None)
        self.tasker = self.resource = self._action = None  # the action's closure holds self: break the cycle
        self._request, self._results, self._failure, self.last_frame = ([], False, {}), None, None, None
        try:
            if tasker is not None:
                destroy_native(tasker)
                tasker._resource_holder = tasker._controller_holder = None
        finally:
            if resource is not None:
                destroy_native(resource)
                for holder in ("_custom_action_holder", "_custom_recognition_holder"):
                    getattr(resource, holder, {}).clear()


def judged(name: str, reco) -> dict:
    """JSON-friendly summary of a RecognitionDetail (None when the recognition could not start).

    A hit keeps the best result; a miss keeps the best score among all candidates and, for OCR, the
    texts that were read, so a near miss can be told from an absent element.
    """
    if reco is None:
        return {"node": name, "hit": False, "box": None, "detail": {"error": "recognition did not start"}}
    error = _find_error(reco.raw_detail) or _find_error([dataclasses.asdict(item) if dataclasses.is_dataclass(item)
                                                         else item for item in reco.all_results or []])
    best = reco.best_result
    if dataclasses.is_dataclass(best):
        detail = _short(dataclasses.asdict(best))
    else:
        candidates = []
        for item in reco.all_results or []:
            candidates.append(dataclasses.asdict(item) if dataclasses.is_dataclass(item) else item)
        scores = [_score(item) for item in candidates]
        scores = [score for score in scores if score is not None]
        detail = {"best_score": round(max(scores), 4) if scores else None}
        texts = [item.get("text") for item in candidates if isinstance(item, dict) and item.get("text")]
        if texts:
            detail["texts"] = texts[:16]
        if not candidates and isinstance(reco.raw_detail, dict):
            detail["raw"] = _short(reco.raw_detail)
    if error:
        detail = {**(detail or {}), "error": error}
    return {"node": name, "hit": bool(reco.hit), "box": list(reco.box) if reco.box else None,
            "algorithm": str(getattr(reco.algorithm, "value", reco.algorithm)), "detail": detail}


def _find_error(value, depth=0):
    """The first "error" string anywhere in a (nested) recognition detail: custom recognitions report failures that
    way, and And/Or nodes carry their children's details."""
    if depth > 8:
        return None
    if isinstance(value, dict):
        if isinstance(value.get("error"), str) and value["error"]:
            return value["error"]
        value = list(value.values())
    if isinstance(value, (list, tuple)):
        for item in value:
            found = _find_error(item, depth + 1)
            if found:
                return found
    return None


def _jsonable(value):
    """json.dumps fallback: recognition details can carry images (And/Or sub-results)."""
    shape = getattr(value, "shape", None)
    if shape is not None:
        return f"<array {list(shape)}>"
    return str(value)


def _score(item):
    if not isinstance(item, dict):
        return None
    if isinstance(item.get("score"), (int, float)):
        return float(item["score"])
    inner = item.get("detail")
    if isinstance(inner, dict) and isinstance(inner.get("score"), (int, float)):
        return float(inner["score"])
    return None


def full_roi_override(node: dict, width: int = FRAME[0], height: int = FRAME[1]) -> dict:
    """Pipeline override that widens a node's ROI to the whole width x height frame (built-in and nikki.ui_template).

    Returns {} for And/Or (their sub-recognitions carry their own ROIs) and anything else without one. Widening
    also drops the positional constraint between a ui_template's main template and its fallback_all templates.
    """
    whole = [0, 0, int(width), int(height)]
    reco = node.get("recognition") or {}
    kind = reco.get("type") if isinstance(reco, dict) else reco
    param = reco.get("param", {}) if isinstance(reco, dict) else {}
    if kind in ("TemplateMatch", "OCR", "FeatureMatch", "ColorMatch", "NeuralNetworkDetect"):
        return {"recognition": {"type": kind, "param": {**param, "roi": whole, "roi_offset": [0, 0, 0, 0]}}}
    if kind == "Custom":
        custom = json.loads(json.dumps(param.get("custom_recognition_param") or {}))
        if not isinstance(custom, dict) or "roi" not in custom:
            return {}
        custom["roi"] = whole
        for spec in custom.get("fallback_all") or []:
            if isinstance(spec, dict) and "roi" in spec:
                spec["roi"] = whole
        return {"recognition": {"type": kind, "param": {**param, "custom_recognition_param": custom}}}
    return {}


def _short(value):
    if isinstance(value, dict):
        keep = {k: value[k] for k in ("score", "text", "template", "box", "error", "blocking", "page",
                                      "detail") if k in value}
        if isinstance(keep.get("detail"), dict):
            keep["detail"] = _short(keep["detail"])
        if isinstance(keep.get("score"), float):
            keep["score"] = round(keep["score"], 4)
        return keep or {k: value[k] for k in list(value)[:4]}
    if isinstance(value, list):
        return [_short(item) for item in value[:3]]
    return value


def agent_recognitions() -> dict:
    """The agent's custom recognitions, with their analyze unwrapped from the task-session guard."""
    if str(AGENT) not in sys.path:
        sys.path.insert(0, str(AGENT))
    # Importing maa.agent reopens the binding in AgentServer mode, after which Resource calls in this
    # process go to the wrong library and crash. registration only needs the AgentServer name, which
    # local registration never calls, so stand in a placeholder for it.
    if "maa.agent" not in sys.modules:
        import types
        package, server = types.ModuleType("maa.agent"), types.ModuleType("maa.agent.agent_server")
        package.__path__ = []

        class AgentServer:  # never used under _LOCAL_REGISTRATION
            pass

        server.AgentServer = AgentServer
        package.agent_server = server
        sys.modules["maa.agent"], sys.modules["maa.agent.agent_server"] = package, server
    import registration
    token = registration._LOCAL_REGISTRATION.set(True)  # do not register on AgentServer
    try:
        import recognition.crown  # noqa: F401
        import recognition.ui_template  # noqa: F401
    finally:
        registration._LOCAL_REGISTRATION.reset(token)
    instances = {}
    for name, cls in registration._RECOGNITION_TYPES.items():
        original = getattr(cls.analyze, "__wrapped__", cls.analyze)
        unguarded = type(cls.__name__ + "Probe", (cls,), {"analyze": original})
        instances[name] = unguarded()
    return instances


def read_frame(path: Path):
    """The saved frame at `path` as a BGR array; refused unless it is 16:9 (the resources are 1280x720 and another
    aspect would not scale to them)."""
    import cv2

    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image is None:
        raise ProbeError(f"could not read {path}")
    height, width = image.shape[:2]
    if abs(width * 9 - height * 16) > 16:
        raise ProbeError(f"{path} is {width}x{height}, not 16:9")
    return image


def frame_controller(path: Path | None = None):
    """A controller whose every capture is the saved frame at `path`, scaled to 720p by the core like a
    live capture. It refuses every input. (The pip runtime has no MaaDbgControlUnit.)

    Its frame is replaceable: ``controller.show(image)`` makes the next capture that image (the core rescales a
    frame of another 16:9 size). Without `path` it captures nothing until shown one. Replays over many saved frames
    use one such controller through scripts/android/replay.py, never one controller or Recognizer per frame."""
    from maa.controller import CustomController

    class FrameController(CustomController):
        image = None

        def show(self, image):
            self.image = image

        def connect(self):
            return True

        def request_uuid(self):
            return f"android-probe-frame:{path}" if path is not None else "android-probe-frame"

        def screencap(self):
            if self.image is None:
                raise ProbeError("no frame shown")
            return self.image

        def start_app(self, intent):
            return False

        stop_app = start_app

        def click(self, x, y):
            return False

        def swipe(self, x1, y1, x2, y2, duration):
            return False

        def touch_down(self, contact, x, y, pressure):
            return False

        touch_move = touch_down

        def touch_up(self, contact):
            return False

        def click_key(self, keycode):
            return False

        def input_text(self, text):
            return False

        key_down = key_up = click_key

    image = read_frame(path) if path is not None else None  # before anything native exists
    controller = FrameController()
    try:
        controller.show(image)
        controller.set_screenshot_target_short_side(FRAME[1])
        if not controller.post_connection().wait().succeeded:
            raise ProbeError(f"could not load {path} as a frame" if path is not None else "could not connect")
    except BaseException:
        destroy_native(controller)
        raise
    return controller


NATIVE_DESTROYED: dict[str, int] = {}  # destroy calls destroy_native made, by maafw function (tests read it)


def destroy_native(obj) -> bool:
    """Free a maafw Tasker, Resource or Controller now instead of whenever the garbage collector gets to it (the
    binding frees them only in __del__); its __del__ then does nothing. Free a tasker before what it is bound to.

    Only an object that owns a live handle is destroyed; its handle is then cleared, and only then, so a cleared
    handle means a destroy call ran. Returns whether one did."""
    from maa.controller import Controller
    from maa.library import Library
    from maa.resource import Resource
    from maa.tasker import Tasker

    for kind, destroy in ((Tasker, "MaaTaskerDestroy"), (Resource, "MaaResourceDestroy"),
                          (Controller, "MaaControllerDestroy")):
        if isinstance(obj, kind):
            if not (getattr(obj, "_handle", None) and getattr(obj, "_own", False)):
                return False
            getattr(Library.framework(), destroy)(obj._handle)
            obj._handle = None
            NATIVE_DESTROYED[destroy] = NATIVE_DESTROYED.get(destroy, 0) + 1
            return True
    raise TypeError(f"not a maafw object: {type(obj).__name__}")


def recognition_nodes(pattern: str | None) -> list[str]:
    """Names of pipeline nodes that recognize something (not DirectHit), optionally filtered by regex."""
    names = []
    for path in sorted((RESOURCE / "pipeline").glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        for name, node in data.items():
            if not isinstance(node, dict):
                continue
            reco = node.get("recognition", "DirectHit")
            kind = reco.get("type") if isinstance(reco, dict) else reco
            if kind in (None, "DirectHit"):
                continue
            if pattern and not re.search(pattern, name):
                continue
            names.append(name)
    return names
