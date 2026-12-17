"""RunRegistry 测试（run-ledger plan Task 2）：seq 单调、token 合并、淘汰、快照形状、存活语义。"""
from app.services.run_registry import RunRegistry


def test_seq_monotonic():
    r = RunRegistry()
    r.register("r1", "s1")
    assert r.append("r1", {"type": "references", "references": []}) == 1
    assert r.append("r1", {"type": "tool_call_started", "name": "x", "tool_call_id": "t1"}) == 2
    assert r.append("r1", {"type": "token", "token": "a"}) == 3


def test_token_frames_coalesce():
    r = RunRegistry()
    r.register("r1", "s1")
    assert r.append("r1", {"type": "token", "token": "你"}) == 1
    assert r.append("r1", {"type": "token", "token": "好"}) == 2  # 合并进同一事件，seq 重排为最新
    assert r.append("r1", {"type": "token", "token": "！"}) == 3
    snap = r.snapshot_for_run("r1")
    assert len(snap) == 1
    assert snap[0]["token"] == "你好！" and snap[0]["seq"] == 3
    # token 后跟非 token → 正常新增
    assert r.append("r1", {"type": "references", "references": []}) == 4
    assert len(r.snapshot_for_run("r1")) == 2


def test_maxlen_eviction():
    r = RunRegistry(max_events=5)
    r.register("r1", "s1")
    for i in range(8):
        r.append("r1", {"type": "tool_call_started", "name": f"t{i}", "tool_call_id": f"id{i}"})
    snap = r.snapshot_for_run("r1")
    assert len(snap) == 5  # 只留最近 5 条
    assert snap[-1]["seq"] == 8  # seq 仍单调


def test_snapshot_for_session_shape():
    r = RunRegistry()
    r.register("r1", "s1")
    r.register("r2", "s1")
    r.register("r3", "s2")
    r.append("r1", {"type": "token", "token": "hi"})
    r.append("r2", {"type": "references", "references": []})
    snap = r.snapshot_for_session("s1")
    assert [x["run_id"] for x in snap] == ["r1", "r2"]
    assert all(x["session_id"] == "s1" for x in snap)
    assert snap[0]["seq"] == 1 and snap[0]["events"][0]["token"] == "hi"
    assert snap[1]["seq"] == 1
    assert r.snapshot_for_session("nope") == []


def test_is_alive_and_pop():
    r = RunRegistry()
    r.register("r1", "s1")
    assert r.is_alive("r1") is True
    assert r.is_alive("unknown") is False
    r.pop("r1")
    assert r.is_alive("r1") is False
    assert r.snapshot_for_session("s1") == []
    # append 未注册 run → 安全 no-op（seq 0），不炸
    assert r.append("ghost", {"type": "token", "token": "x"}) == 0


def test_live_run_ids():
    r = RunRegistry()
    r.register("r1", "s1")
    r.register("r2", "s2")
    assert set(r.live_run_ids()) == {"r1", "r2"}
    r.pop("r1")
    assert r.live_run_ids() == ["r2"]


def test_token_coalesce_reseq_monotonic():
    """合并 token 的 seq 必须更新为最新值——前端 inSnapshot 按 seq>lastSeq 过滤，
    复用旧 seq 会让续流 token 被丢弃（评审 Critical 2）。"""
    r = RunRegistry()
    r.register("r1", "s1")
    assert r.append("r1", {"type": "token", "token": "a"}) == 1
    assert r.append("r1", {"type": "token", "token": "b"}) == 2
    assert r.append("r1", {"type": "token", "token": "c"}) == 3
    snap = r.snapshot_for_run("r1")
    assert len(snap) == 1 and snap[0]["token"] == "abc" and snap[0]["seq"] == 3


def test_snapshot_contract_fields():
    """run_attach 快照必须携带前端 parseRunSnapshot 消费的元数据（评审 Critical 2）。"""
    r = RunRegistry()
    r.register("r1", "s1", question="帮我查部署", client_turn_id="t-9")
    r.append("r1", {"type": "token", "token": "hi"})
    snap = r.snapshot_for_session("s1")[0]
    assert snap["question"] == "帮我查部署"
    assert snap["client_turn_id"] == "t-9"
    assert snap["adoptable"] is True
    assert snap["last_seq"] == snap["seq"] == 1
