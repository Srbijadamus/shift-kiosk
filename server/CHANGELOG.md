# CHANGELOG — Shift Kiosk Server

## 2026-06-23

### Fixed: WebSocket reconnect loop (server.py lines 917–935)

**Root cause 1 — swallowed init exception (was line 923):**
- `except Exception as e: log.error(f"WS init: {e}")` used f-string formatting on
  `WebSocketDisconnect`, whose `__str__` returns `""` → log showed `"WS init: "` with no message.
- After logging, execution continued past the failed init into the keepalive task and
  receive loop with a dead WebSocket — causing an immediate second failure.
- **Fix:** Split into `except WebSocketDisconnect` (INFO + early return) and
  `except Exception` (`log.error("WS init: %s", e, exc_info=True)` + early return).
  Both handlers call `manager.disconnect(ws)` and `return` so the dead socket is
  cleaned up immediately and no keepalive/receive loop is started on a broken connection.

**Root cause 2 — ConnectionResetError not caught in receive loop (was line 932):**
- `except WebSocketDisconnect: pass` only catches clean WebSocket close frames.
- `ConnectionResetError: [WinError 10054]` (remote host reset) propagated unhandled,
  causing uvicorn to log `Exception in callback _ProactorBasePipeTransport._call_connection_lost`.
- **Fix:** Changed to `except Exception: pass` to absorb both clean disconnects and
  TCP resets without crashing the handler or flooding the log.

**What was NOT the cause:**
- `ConnectionManager.broadcast()` already had correct per-client exception handling
  and dead-socket cleanup — no change needed there.
