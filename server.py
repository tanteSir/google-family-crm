#!/usr/bin/env python3
"""谷歌家庭组客户管理系统 - 本地 Web 服务与 REST API（仅监听 127.0.0.1）"""

from __future__ import annotations

import argparse
import json
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from crm import BASE_DIR, CrmStore, seed_demo_data

WEB_INDEX_PATH = BASE_DIR / "web" / "index.html"
DB_LOCK = threading.Lock()


def make_handler(store: CrmStore, web_index_path: Path = WEB_INDEX_PATH) -> type[BaseHTTPRequestHandler]:
    class CrmRequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            # 保持终端输出简洁
            pass

        def _send_bytes(self, status: int, content_type: str, body: bytes, extra_headers: dict[str, str] | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, "application/json; charset=utf-8", body)

        def _send_error_json(self, status: int, message: str) -> None:
            self._send_json(status, {"error": message})

        def _read_json_body(self) -> dict[str, Any]:
            length_str = self.headers.get("Content-Length", "0")
            try:
                length = int(length_str)
            except ValueError:
                raise ValueError("无效的 Content-Length")
            if length <= 0:
                return {}
            if length > 10 * 1024 * 1024:
                raise ValueError("请求体过大（超过 10MB）")
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
            except Exception as exc:
                raise ValueError(f"JSON 解析失败：{exc}")
            if not isinstance(data, dict):
                raise ValueError("请求体必须是 JSON 对象")
            return data

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)

            try:
                if path in ("/", "/index.html"):
                    if not web_index_path.is_file():
                        self._send_error_json(HTTPStatus.NOT_FOUND, "前端页面 web/index.html 不存在")
                        return
                    self._send_bytes(HTTPStatus.OK, "text/html; charset=utf-8", web_index_path.read_bytes())
                    return

                if path == "/api/health":
                    self._send_json(HTTPStatus.OK, {"ok": True, "app": "google-family-crm"})
                    return

                if path == "/api/state":
                    with DB_LOCK:
                        state = store.get_enriched_state()
                    self._send_json(HTTPStatus.OK, state)
                    return

                if path == "/api/reminders":
                    days_param = query.get("days", [None])[0]
                    days = int(days_param) if days_param not in (None, "") else None
                    with DB_LOCK:
                        items = store.get_reminders(days=days)
                    self._send_json(HTTPStatus.OK, {"reminders": items, "count": len(items)})
                    return

                if path == "/api/export/customers.csv":
                    with DB_LOCK:
                        c_csv, _ = store.export_csv()
                        content = c_csv.read_bytes()
                    self._send_bytes(
                        HTTPStatus.OK,
                        "text/csv; charset=utf-8",
                        content,
                        {"Content-Disposition": 'attachment; filename="google_family_customers.csv"'},
                    )
                    return

                if path == "/api/export/renewals.csv":
                    with DB_LOCK:
                        _, r_csv = store.export_csv()
                        content = r_csv.read_bytes()
                    self._send_bytes(
                        HTTPStatus.OK,
                        "text/csv; charset=utf-8",
                        content,
                        {"Content-Disposition": 'attachment; filename="google_family_renewals.csv"'},
                    )
                    return

                if path.startswith("/api/inbox/"):
                    filename = unquote(path[len("/api/inbox/"):])
                    with DB_LOCK:
                        text = store.read_inbox_file(filename)
                    self._send_json(HTTPStatus.OK, {"filename": filename, "content": text})
                    return

                self._send_error_json(HTTPStatus.NOT_FOUND, f"未知路径：{path}")
            except FileNotFoundError as exc:
                self._send_error_json(HTTPStatus.NOT_FOUND, str(exc))
            except ValueError as exc:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
            except Exception as exc:
                self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, f"服务器错误：{exc}")

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path

            try:
                if path == "/api/customers":
                    body = self._read_json_body()
                    with DB_LOCK:
                        cust = store.add_customer(
                            email=body.get("email", ""),
                            wechat_name=body.get("wechat_name", ""),
                            price=float(body["price"]) if body.get("price") not in (None, "") else 0.0,
                            source=body.get("source", ""),
                            source_nickname=body.get("source_nickname", ""),
                            family_group=body.get("family_group") or body.get("family_group_id") or "",
                            billing_cycle=body.get("billing_cycle") or "月付",
                            custom_days=body.get("custom_days"),
                            first_order_date=body.get("first_order_date"),
                            expire_date=body.get("expire_date"),
                            renewal_count=int(body.get("renewal_count") or 0),
                            total_paid=body.get("total_paid"),
                            status=body.get("status") or "active",
                            notes=body.get("notes", ""),
                            force=bool(body.get("force", False)),
                        )
                    self._send_json(HTTPStatus.CREATED, {"customer": cust})
                    return

                if path == "/api/customers/batch-import":
                    body = self._read_json_body()
                    records = body.get("records")
                    if records is None:
                        raise ValueError("缺少 records 数组")
                    on_dup = body.get("on_duplicate", "skip")
                    with DB_LOCK:
                        result = store.batch_import(records, on_duplicate=on_dup)
                    self._send_json(HTTPStatus.OK, result)
                    return

                if path.startswith("/api/customers/") and path.endswith("/renew"):
                    cid = unquote(path[len("/api/customers/") : -len("/renew")])
                    body = self._read_json_body()
                    with DB_LOCK:
                        cust, ren = store.renew_customer(
                            cid,
                            price=float(body["price"]) if body.get("price") not in (None, "") else None,
                            billing_cycle=body.get("billing_cycle"),
                            custom_days=body.get("custom_days"),
                            renew_date=body.get("renew_date"),
                            new_expire_date=body.get("new_expire_date"),
                            base_mode=body.get("base_mode", "auto"),
                            notes=body.get("notes", ""),
                        )
                    self._send_json(HTTPStatus.OK, {"customer": cust, "renewal": ren})
                    return

                if path.startswith("/api/customers/") and path.endswith("/churn"):
                    cid = unquote(path[len("/api/customers/") : -len("/churn")])
                    body = self._read_json_body()
                    with DB_LOCK:
                        cust = store.churn_customer(cid, notes=body.get("notes"))
                    self._send_json(HTTPStatus.OK, {"customer": cust})
                    return

                if path == "/api/groups":
                    body = self._read_json_body()
                    with DB_LOCK:
                        grp = store.add_group(
                            name=body.get("name", ""),
                            owner_email=body.get("owner_email", ""),
                            capacity=int(body["capacity"]) if body.get("capacity") not in (None, "") else None,
                            region=body.get("region", ""),
                            notes=body.get("notes", ""),
                            plan_type=body.get("plan_type"),
                            start_date=body.get("start_date"),
                            monthly_cost=float(body["monthly_cost"]) if body.get("monthly_cost") not in (None, "") else None,
                        )
                    self._send_json(HTTPStatus.CREATED, {"group": grp})
                    return

                if path.startswith("/api/inbox/") and path.endswith("/mark-done"):
                    filename = unquote(path[len("/api/inbox/") : -len("/mark-done")])
                    body = self._read_json_body()
                    done = bool(body.get("done", True))
                    with DB_LOCK:
                        processed = store.mark_inbox_done(filename, done=done)
                    self._send_json(HTTPStatus.OK, {"processed_inbox": processed})
                    return

                self._send_error_json(HTTPStatus.NOT_FOUND, f"未知路径：{path}")
            except ValueError as exc:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
            except Exception as exc:
                self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, f"服务器错误：{exc}")

        def do_PUT(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path

            try:
                if path.startswith("/api/customers/"):
                    cid = unquote(path[len("/api/customers/"):])
                    body = self._read_json_body()
                    with DB_LOCK:
                        cust = store.update_customer(cid, **body)
                    self._send_json(HTTPStatus.OK, {"customer": cust})
                    return

                if path.startswith("/api/groups/"):
                    gid = unquote(path[len("/api/groups/"):])
                    body = self._read_json_body()
                    with DB_LOCK:
                        grp = store.update_group(gid, **body)
                    self._send_json(HTTPStatus.OK, {"group": grp})
                    return

                if path == "/api/settings":
                    body = self._read_json_body()
                    with DB_LOCK:
                        settings = store.update_settings(
                            remind_days_before=body.get("remind_days_before"),
                            default_group_capacity=body.get("default_group_capacity"),
                            reminder_template=body.get("reminder_template"),
                        )
                    self._send_json(HTTPStatus.OK, {"settings": settings})
                    return

                self._send_error_json(HTTPStatus.NOT_FOUND, f"未知路径：{path}")
            except ValueError as exc:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
            except Exception as exc:
                self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, f"服务器错误：{exc}")

        def do_DELETE(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path

            try:
                if path.startswith("/api/customers/"):
                    cid = unquote(path[len("/api/customers/"):])
                    with DB_LOCK:
                        cust = store.delete_customer(cid)
                    self._send_json(HTTPStatus.OK, {"deleted": cust})
                    return

                if path.startswith("/api/groups/"):
                    gid = unquote(path[len("/api/groups/"):])
                    with DB_LOCK:
                        grp = store.delete_group(gid)
                    self._send_json(HTTPStatus.OK, {"deleted": grp})
                    return

                self._send_error_json(HTTPStatus.NOT_FOUND, f"未知路径：{path}")
            except ValueError as exc:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
            except Exception as exc:
                self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, f"服务器错误：{exc}")

    return CrmRequestHandler


def create_server(
    host: str = "127.0.0.1",
    port: int = 18765,
    data_dir: str | None = None,
    inbox_dir: str | None = None,
    demo: bool = False,
) -> ThreadingHTTPServer:
    store = CrmStore(data_dir=data_dir, inbox_dir=inbox_dir)
    db = store.ensure_initialized()
    if demo and not db["family_groups"] and not db["customers"]:
        seed_demo_data(store, force=True)
    handler_cls = make_handler(store)
    return ThreadingHTTPServer((host, port), handler_cls)


def main() -> int:
    parser = argparse.ArgumentParser(description="谷歌家庭组客户管理系统 Web 服务")
    parser.add_argument("--port", type=int, default=18765, help="监听端口（默认 18765）")
    parser.add_argument("--data-dir", help="自定义数据目录（默认 ./data）")
    parser.add_argument("--inbox-dir", help="自定义微信流收件箱目录（默认 ./inbox）")
    parser.add_argument("--demo", action="store_true", help="以脱敏演示数据模式启动（默认使用隔离目录 ./data-demo）")
    args = parser.parse_args()

    effective_data_dir = args.data_dir or (str(BASE_DIR / "data-demo") if args.demo else None)
    srv = create_server(
        host="127.0.0.1",
        port=args.port,
        data_dir=effective_data_dir,
        inbox_dir=args.inbox_dir,
        demo=args.demo,
    )
    actual_port = srv.server_address[1]
    mode_tag = "【演示模式 data-demo】" if args.demo else ""
    print(f"谷歌家庭组客户管理系统{mode_tag}已启动：http://127.0.0.1:{actual_port}")
    print("按 Ctrl+C 停止服务。")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止。")
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
