"""打包成无窗口 exe 时日志 handler 绑到 None 的修复回归。

背景：模块导入时 logging.basicConfig() 已经执行，而无窗口 exe 里那会儿 sys.stderr 是 None，
root 的 StreamHandler.stream 就永久绑成 None；后续把 sys.stderr 指向 backend.log 也没用，
每条业务日志都会抛 "Logging error: 'NoneType' object has no attribute 'write'"。
"""
import io
import logging

from backend import main as main_mod


def test_relink_root_log_stream_repairs_none_stream():
    root = logging.getLogger()
    old_handlers = root.handlers[:]
    buf = io.StringIO()
    h = logging.StreamHandler(io.StringIO())
    h.stream = None  # 模拟导入期 sys.stderr 为 None 时建出来的 handler
    root.handlers = [h]
    try:
        fixed = main_mod._relink_root_log_stream(buf)
        assert fixed == 1
        assert h.stream is buf
        lg = logging.getLogger("pomeloz.test.relink")
        lg.propagate = True
        lg.warning("hello-relink")
        assert "hello-relink" in buf.getvalue()
    finally:
        root.handlers = old_handlers


def test_relink_root_log_stream_leaves_healthy_handler_alone():
    root = logging.getLogger()
    old_handlers = root.handlers[:]
    own = io.StringIO()
    h = logging.StreamHandler(own)
    root.handlers = [h]
    try:
        assert main_mod._relink_root_log_stream(io.StringIO()) == 0
        assert h.stream is own
    finally:
        root.handlers = old_handlers