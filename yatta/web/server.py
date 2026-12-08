import asyncio
from datetime import timedelta

import uvicorn
from quart import Quart, send_from_directory, websocket
from quart_auth import QuartAuth
from quart_schema import QuartSchema

from yatta.core import Yatta
from yatta.utils import SRC_DIR
from yatta.web.dev import SERVER_DEV_PORT, run_frontend_dev, setup_frontend_dev

from .api import create_api


class Server:
    def __init__(
        self,
        yatta: Yatta,
        port=5000,
        host="0.0.0.0",
        hmr=False,
        secret_key: str | None = None,
        access_timeout: timedelta = timedelta(minutes=15),
        dev=False,
        vite_frontend=False,
        secure_cookies: bool | None = None,
        *,
        quart_kwargs: dict = {},
        quart_auth_kwargs: dict = {},
        quart_schema_kwargs: dict = {},
    ):
        self.quart_kwargs = quart_kwargs
        self.quart_auth_kwargs = quart_auth_kwargs
        self.quart_schema_kwargs = quart_schema_kwargs

        self.yatta = yatta
        self.host = host
        self.port = port
        self.dev = dev
        self.hmr = hmr
        self.vite_frontend = vite_frontend

        if secret_key is None:
            if not dev:
                raise ValueError("secret_key is required for production")
            secret_key = "dev_default_key"

        self.secret_key = secret_key
        # secure cookies are dropped by browsers over plain http, so allow opting
        # out for servers without TLS; default to secure everywhere but dev
        self.secure_cookies = (not dev) if secure_cookies is None else secure_cookies
        if not self.secure_cookies and not dev:
            print(
                "Warning: secure_cookies=False; session cookies will be sent "
                "unencrypted over http."
            )
        self.access_timeout = access_timeout
        self.app = self.setup_app()

    def setup_app(self):
        api = create_api(self.yatta, self.secret_key, self.access_timeout)
        file_change_event = asyncio.Event()

        app = Quart(__name__, **self.quart_kwargs)
        app.config["SECRET_KEY"] = self.secret_key
        QuartAuth(
            app, **{"cookie_secure": self.secure_cookies, **self.quart_auth_kwargs}
        )
        QuartSchema(app, openapi_path="/api/openapi.json", **self.quart_schema_kwargs)

        app.register_blueprint(api)

        if self.yatta.static_files is not None:
            for name, path in self.yatta.static_files.items():

                @app.route(f"/files/{name}/<path:fpath>")
                async def files(fpath: str):
                    return await send_from_directory(path, fpath)

        if not self.vite_frontend:

            @app.route("/assets/<path:fpath>")
            async def assets(fpath: str):
                return await send_from_directory(
                    SRC_DIR / "client" / "dist" / "assets", fpath
                )

            @app.route("/", defaults={"path": ""})
            @app.route("/<path:path>")
            async def all(path: str):
                print(path)
                return await send_from_directory(
                    SRC_DIR / "client" / "dist", "index.html"
                )

        @app.get("/api/config")
        async def config():
            return {"hmr": self.hmr}

        if self.hmr:
            # one queue per connected client, so every client gets every reload
            hmr_clients: set[asyncio.Queue] = set()

            @app.websocket("/hmr")
            async def hmr():
                queue = asyncio.Queue()
                hmr_clients.add(queue)
                try:
                    while True:
                        await queue.get()
                        await websocket.send("reload")
                finally:
                    hmr_clients.discard(queue)

            async def broadcast_changes():
                while True:
                    await file_change_event.wait()
                    file_change_event.clear()
                    for queue in hmr_clients:
                        queue.put_nowait(None)

        @app.before_serving
        async def setup():
            if self.hmr:
                print("Setting up file watcher for hot module reloading...")
                # keep references so the tasks aren't garbage collected
                self._hmr_tasks = [asyncio.create_task(broadcast_changes())]
                for component in self.yatta.task.values():
                    if component.dev:
                        print(f"Watching component '{component.name}' for changes...")
                        self._hmr_tasks.append(
                            asyncio.create_task(component.watch(file_change_event))
                        )

        return app

    def run(self):
        return self.run_dev() if self.dev else self.run_prod()

    def run_dev(self):
        if self.vite_frontend:
            print("Routing through frontend dev server...")
            dev_setup = setup_frontend_dev()
            if not dev_setup:
                print("Failed to set up frontend development server. Exiting.")
                return
            run_frontend_dev(port=self.port)
            with self.yatta.session():
                self.app.run(
                    port=SERVER_DEV_PORT, host=self.host, debug=True, use_reloader=True
                )
        else:
            with self.yatta.session():
                self.app.run(
                    port=self.port, host=self.host, debug=True, use_reloader=True
                )

    def run_prod(self):
        with self.yatta.session():
            uvicorn.run(self.app, port=self.port, host=self.host)
