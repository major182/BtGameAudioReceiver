"""状態と、その移り変わり（06 の 2.1・2.2）。

画面や Bluetooth の部品は「出来事」をこのクラスに渡すだけにし、
次にどの状態へ進むかの判断はここに集める。判断が1か所にあると、
06 の 2.2 の表と1行ずつ突き合わせてテストできる。
"""

from enum import Enum, auto

from bt_game_audio_receiver.core.failures import Failure


class State(Enum):
    """ツールの状態（06 の 2.1）。"""

    STOPPED = auto()  # 停止中
    SWITCHING = auto()  # 切り替え中
    STARTING = auto()  # 起動中
    WAITING = auto()  # 待機中
    CONNECTING = auto()  # 接続中
    PLAYING = auto()  # 再生中
    REVERTING = auto()  # 戻し中
    FAILED = auto()  # 失敗


class Event(Enum):
    """状態を動かす出来事（06 の 2.2 の「出来事」の列）。"""

    START = auto()  # 「開始」を押す
    SWITCH_OK = auto()  # 切り替え成功
    INIT_OK = auto()  # 部品の初期化に成功
    PEER_CONNECTED = auto()  # ゲーム機がつないできた
    STREAM_OPENED = auto()  # 音の通り道が開いた
    PEER_DISCONNECTED = auto()  # ゲーム機が切れた
    STOP = auto()  # 「停止」を押す
    CLOSE = auto()  # 窓を閉じる
    REVERT_OK = auto()  # 戻せた
    RETRY = auto()  # 「もう一度」
    REVERT_REQUEST = auto()  # 「Windows に戻す」


# 部品を開いてからの状態。「停止」・窓を閉じると戻し中へ進む
_RUNNING = {State.WAITING, State.CONNECTING, State.PLAYING}

# 出来事だけで決まる移り変わり（いまの状態, 出来事）→ 次の状態
_TRANSITIONS: dict[tuple[State, Event], State] = {
    (State.STOPPED, Event.START): State.SWITCHING,
    (State.STARTING, Event.INIT_OK): State.WAITING,
    (State.WAITING, Event.PEER_CONNECTED): State.CONNECTING,
    (State.CONNECTING, Event.STREAM_OPENED): State.PLAYING,
    (State.PLAYING, Event.PEER_DISCONNECTED): State.WAITING,
    # つないでいる途中で切れることがある（実機で、つなぎ直されるのを確かめた）
    (State.CONNECTING, Event.PEER_DISCONNECTED): State.WAITING,
    (State.STARTING, Event.CLOSE): State.REVERTING,
    (State.REVERTING, Event.REVERT_OK): State.STOPPED,
}
for _s in _RUNNING:
    _TRANSITIONS[(_s, Event.STOP)] = State.REVERTING
    _TRANSITIONS[(_s, Event.CLOSE)] = State.REVERTING

# 失敗した段階ごとの「もう一度」のやり直し先
_RETRY_TARGET: dict[State, State] = {
    State.SWITCHING: State.SWITCHING,
    State.STARTING: State.STARTING,
    State.WAITING: State.STARTING,  # 部品を開き直す
    State.CONNECTING: State.STARTING,
    State.PLAYING: State.STARTING,
    State.REVERTING: State.REVERTING,
}


class StateMachine:
    """状態を持ち、出来事を受けて次の状態へ進める。"""

    def __init__(self) -> None:
        self.state = State.STOPPED
        # 失敗したときに、どの段階だったか（やり直し先と、戻す必要があるかの判断に使う）
        self.failed_from: State | None = None
        self.failure: Failure | None = None
        # 切り替え中に窓が閉じられたら、切り替えが終わるのを待ってから戻す（BR-02）
        self.close_requested = False

    @property
    def driver_switched(self) -> bool:
        """失敗のとき、ドライバーが WinUSB に切り替わったままか。

        切り替え中の失敗は「切り替わらなかった」とみなす。それ以外の段階は切り替えた後。
        """
        return self.failed_from is not None and self.failed_from is not State.SWITCHING

    def handle(self, event: Event) -> bool:
        """出来事を受けて状態を進める。

        その状態で意味のない出来事（停止の後に届いた「ゲーム機が切れた」など）は無視し、
        False を返す。Bluetooth の知らせは画面の操作と前後して届くことがあるため、
        例外にせず無視する。
        """
        if self.state is State.FAILED:
            return self._handle_failed(event)
        if self.state is State.SWITCHING:
            return self._handle_switching(event)
        nxt = _TRANSITIONS.get((self.state, event))
        if nxt is None:
            return False
        self.state = nxt
        return True

    def fail(self, failure: Failure) -> None:
        """どの状態からでも失敗へ進む。どの段階で失敗したかを覚えておく。"""
        if self.state is State.FAILED:
            # 失敗の画面のままもう一度失敗の知らせが来ても、最初の段階を覚えておく
            self.failure = failure
            return
        self.failed_from = self.state
        self.failure = failure
        self.state = State.FAILED
        # 切り替え中の「閉じる」の予約は失敗で取り消す。残すと「もう一度」で切り替えに
        # 成功したとき、何も押していないのに戻し中へ進んでしまう。失敗の画面で閉じる操作は
        # _handle_failed の CLOSE が受ける
        self.close_requested = False

    def _handle_switching(self, event: Event) -> bool:
        if event is Event.CLOSE:
            self.close_requested = True
            return True
        if event is Event.SWITCH_OK:
            self.state = State.REVERTING if self.close_requested else State.STARTING
            self.close_requested = False
            return True
        return False

    def _handle_failed(self, event: Event) -> bool:
        assert self.failed_from is not None  # 失敗の状態には fail() からしか入らない
        if event is Event.RETRY:
            self.state = _RETRY_TARGET.get(self.failed_from, State.SWITCHING)
        elif event is Event.REVERT_REQUEST and self.driver_switched:
            self.state = State.REVERTING
        elif event is Event.CLOSE:
            self.state = State.REVERTING if self.driver_switched else State.STOPPED
        else:
            return False
        self.failed_from = None
        self.failure = None
        return True
