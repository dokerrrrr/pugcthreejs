"""Render a scene in Chromium for automated previews and visualization."""
from base64 import b64decode
from contextlib import ExitStack, contextmanager
from pathlib import Path
from shutil import which

from . import cli_protocol as cli
from .ugc_storage import atomic_write
from .web_assets import load_web_bundle
from .web_service import SceneStore, background_server


@contextmanager
def browser_page(*, chromium=None, timeout=30_000, selected=None, require_webgl=False):
    try:
        from playwright.sync_api import Error, sync_playwright
    except ModuleNotFoundError as exc:
        if exc.name != "playwright":
            raise
        raise cli.CliError(cli.RESOURCE, "playwright_missing", "Playwright is not installed.",
                           "Install the toolkit with the [render] extra.") from exc
    executable = str(Path(chromium).expanduser().absolute()) if chromium else None
    with ExitStack() as stack:
        playwright = stack.enter_context(sync_playwright())
        candidates = [executable] if executable else [None, *(path for name in (
            "chromium", "chromium-browser", "google-chrome", "google-chrome-stable") if (path := which(name)))]
        failures = []
        webgl_missing = False
        for candidate in dict.fromkeys(candidates):
            with ExitStack() as attempt:
                try:
                    browser = attempt.enter_context(playwright.chromium.launch(
                        executable_path=candidate, timeout=timeout, args=["--enable-unsafe-swiftshader"]))
                    page = browser.new_page()
                    if require_webgl and not page.evaluate("Boolean(document.createElement('canvas').getContext('webgl2'))"):
                        webgl_missing = True
                        failures.append(f"{candidate or 'Playwright Chromium'}: WebGL 2 is unavailable.")
                        continue
                except Error as exc:
                    failures.append(f"{candidate or 'Playwright Chromium'}: {str(exc).splitlines()[0]}")
                    continue
                if selected is not None:
                    selected["executable"] = candidate
                    selected["source"] = "explicit" if executable else "path" if candidate else "playwright"
                yield page
                return
        raise cli.CliError(cli.RESOURCE, "webgl_unavailable" if webgl_missing else "chromium_unavailable",
                           " ".join(failures),
                           "Run python -m playwright install chromium or pass a working --chromium executable.",
                           path=executable, field="--chromium")


def check_chromium(chromium=None):
    load_web_bundle()
    selected = {}
    with browser_page(chromium=chromium, timeout=15_000, selected=selected, require_webgl=True) as page:
        return {"version": page.context.browser.version, "webgl2": True, **selected}


class Renderer:
    profile = None

    def __init__(self, page, endpoint, profile=None):
        from playwright.sync_api import Error

        self.page = page
        self.profile = profile
        errors = []

        def on_error(error):
            errors.append(error)

        self.page.on("pageerror", on_error)
        try:
            self.page.goto(f"{endpoint}/render.html", wait_until="load")
            self.page.wait_for_function("typeof window.pugcRender === 'function'", timeout=15000)
        except Error as exc:
            detail = str(errors[-1]) if errors else str(exc)
            raise cli.CliError(cli.RESOURCE, "render_unavailable", detail,
                               "Check Chromium WebGL and rebuild or reinstall the web bundle.") from exc
        finally:
            self.page.remove_listener("pageerror", on_error)

    def frame(self, url, output, *, resolution=(1280, 720), camera=None, preset="iso", ids=None, island=False):
        png, stats, _ = self.capture(url, output, resolution=resolution, camera=camera, preset=preset,
                                     ids=ids, island=island)
        atomic_write(output, png)
        return stats

    def capture(self, url, output, *, resolution, camera, preset, ids, island, pick=False, pick_depth=False):
        from playwright.sync_api import Error

        width, height = resolution
        try:
            frame = self.page.evaluate("request => window.pugcRender(request)", {
                "url": url, "camera": camera, "preset": preset, "width": width, "height": height,
                "ids": ids, "island": island, "png": True, "pick": pick, "pickDepth": bool(pick and pick_depth),
                "profile": self.profile,
            })
            png = b64decode(frame["png"], validate=True)
            if not png.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("Browser did not return a PNG frame")
            stats = frame["stats"]
            if not isinstance(stats, dict):
                raise ValueError("Browser did not return frame metrics")
            pixels = b64decode(frame["pick"], validate=True) if pick else None
            if pick and not pixels:
                raise ValueError("Browser did not return a pixel index")
            if pick and pick_depth:
                depth = b64decode(frame["pickDepth"], validate=True)
                if not depth or not isinstance(frame.get("pickDepthCamera"), dict):
                    raise ValueError("Browser did not return registered depth and camera evidence")
                pixels = {"ids": pixels, "depth": depth, "camera": frame["pickDepthCamera"]}
        except (Error, KeyError, TypeError, ValueError) as exc:
            raise cli.CliError(cli.RESOURCE, "render_failed", str(exc),
                               "Check Chromium WebGL and the scene resources.", path=output) from exc
        return png, stats, pixels


@contextmanager
def renderer(*scenes, chromium=None, profile=None):
    store = SceneStore()
    urls = [store.publish(scene, str(i)) for i, scene in enumerate(scenes)]
    with background_server(store) as endpoint, browser_page(chromium=chromium, require_webgl=True) as page:
        yield Renderer(page, endpoint, profile), urls
