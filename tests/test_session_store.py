from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from app.agent.session_store import SessionStore
from app.auth import Principal

ADMIN = Principal(role="admin", region=None)
SOUTH_MANAGER = Principal(role="regional_manager", region="华南")
ADMIN_A = Principal(role="admin", region=None, subject="user-a", tenant="tenant-1")
ADMIN_B = Principal(role="admin", region=None, subject="user-b", tenant="tenant-1")
ADMIN_OTHER_TENANT = Principal(
    role="admin",
    region=None,
    subject="user-a",
    tenant="tenant-2",
)


def exchanges(session):
    return [(item["role"], item["content"]) for item in session.messages]


def test_session_store_persists_user_and_final_assistant_messages(tmp_path):
    path = tmp_path / "sessions.sqlite"
    store = SessionStore(path)

    session = store.append_exchange(
        "thread-1", ADMIN, "八月数据", "销售额为100元", expected_generation=0
    )
    assert session is not None

    assert exchanges(session) == [
        ("user", "八月数据"),
        ("assistant", "销售额为100元"),
    ]
    assert exchanges(SessionStore(path).load("thread-1", ADMIN)) == exchanges(session)


def test_session_store_creates_parent_and_merges_structured_context(tmp_path):
    path = tmp_path / "nested" / "sessions.sqlite"
    store = SessionStore(path)
    store.append_exchange(
        "thread-1", ADMIN, "八月数据", "回答", expected_generation=0
    )

    session = store.merge_structured(
        "thread-1",
        ADMIN,
        {"semantic_context": {"view": "sales"}},
        expected_generation=0,
    )

    assert path.exists()
    assert session.structured == {"semantic_context": {"view": "sales"}}


def test_session_store_preserves_concurrent_exchanges_for_one_thread(tmp_path):
    store = SessionStore(tmp_path / "sessions.sqlite")
    questions = [f"问题 {index}" for index in range(8)]
    barrier = Barrier(len(questions))

    def append(question: str) -> None:
        barrier.wait()
        store.append_exchange(
            "thread-1",
            ADMIN,
            question,
            f"回答 {question}",
            expected_generation=0,
        )

    with ThreadPoolExecutor(max_workers=len(questions)) as executor:
        list(executor.map(append, questions))

    messages = store.load("thread-1", ADMIN).messages
    assert sorted(item["content"] for item in messages if item["role"] == "user") == questions
    assert len(messages) == 16


def test_session_store_clear_removes_messages_and_structured_context(tmp_path):
    store = SessionStore(tmp_path / "sessions.sqlite")
    store.append_exchange(
        "thread-1", ADMIN, "问题", "回答", expected_generation=0
    )
    store.merge_structured(
        "thread-1",
        ADMIN,
        {"semantic_context": {"view": "sales"}},
        expected_generation=0,
    )

    store.clear("thread-1", ADMIN)

    assert store.load("thread-1", ADMIN).messages == []
    assert store.load("thread-1", ADMIN).structured == {}


def test_session_store_isolates_same_thread_by_principal(tmp_path):
    store = SessionStore(tmp_path / "sessions.sqlite")
    store.append_exchange(
        "shared-thread", ADMIN, "公司销售额", "100元", expected_generation=0
    )

    assert exchanges(store.load("shared-thread", SOUTH_MANAGER)) == []

    store.append_exchange(
        "shared-thread",
        SOUTH_MANAGER,
        "华南销售额",
        "40元",
        expected_generation=0,
    )

    assert exchanges(store.load("shared-thread", ADMIN)) == [
        ("user", "公司销售额"),
        ("assistant", "100元"),
    ]
    assert exchanges(store.load("shared-thread", SOUTH_MANAGER)) == [
        ("user", "华南销售额"),
        ("assistant", "40元"),
    ]


def test_session_store_isolates_same_role_and_region_by_verified_identity(tmp_path):
    store = SessionStore(tmp_path / "sessions.sqlite")
    store.append_exchange(
        "shared-thread",
        ADMIN_A,
        "A 的问题",
        "A 的回答",
        expected_generation=0,
    )

    assert store.load("shared-thread", ADMIN_B).messages == []
    assert store.load("shared-thread", ADMIN_OTHER_TENANT).messages == []

    assert exchanges(store.load("shared-thread", ADMIN_A)) == [
        ("user", "A 的问题"),
        ("assistant", "A 的回答"),
    ]
