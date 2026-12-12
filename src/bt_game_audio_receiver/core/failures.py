"""失敗の種類と、画面に出す文言（06 の 2.3・BR-05・F-ST-02）。

「何が起きたか」と「次にやること」を必ず組で持たせる。
組にしておくと、文言を足したときに「次にやること」の書き忘れをテストで見つけられる。
"""

from dataclasses import dataclass
from enum import Enum, auto


class Failure(Enum):
    """失敗の種類。"""

    NO_PERMISSION = auto()  # 管理者の許可が得られない
    NO_DEVICE = auto()  # 内蔵の Bluetooth が見つからない
    NO_FIRMWARE = auto()  # ファームウェアが見つからない
    SWITCH_FAILED = auto()  # ドライバーを切り替えられない
    NO_OUTPUT = auto()  # 音の出し先を開けない
    REVERT_FAILED = auto()  # Windows に戻せない
    # イヤホンの鍵が Windows にない（3.5）。係とのやり取りの印に使う。画面には失敗として出さず、
    # 中継をやめたお知らせ（RelayNotice.NO_KEY）として出す（#59・#64 B-2）
    EARPHONE_NO_KEY = auto()
    BT_IN_USE = auto()  # Windows が Bluetooth を使っていて切り替えられない（3.1・#53）


@dataclass(frozen=True)
class FailureMessage:
    """画面に出す文言の組。"""

    what: str  # 何が起きたか
    next_step: str  # 次にやること


MESSAGES: dict[Failure, FailureMessage] = {
    Failure.NO_PERMISSION: FailureMessage(
        "ドライバーを切り替える許可が得られませんでした",
        "「もう一度」を押し、確認の画面で「はい」を選んでください",
    ),
    Failure.NO_DEVICE: FailureMessage(
        "内蔵の Bluetooth が見つかりません",
        "対応していない PC の可能性があります。README の「動作を確かめた環境」をご覧ください",
    ),
    Failure.NO_FIRMWARE: FailureMessage(
        "部品を動かすためのファイルが見つかりません",
        "Windows の Bluetooth のドライバーが入っているか確かめてください",
    ),
    Failure.SWITCH_FAILED: FailureMessage(
        "ドライバーを切り替えられませんでした",
        "「もう一度」を押してください。だめなら PC を再起動してから試してください",
    ),
    Failure.NO_OUTPUT: FailureMessage(
        "音の出し先を開けませんでした",
        "出し先を選び直すか、ヘッドホンなどのつながりを確かめてから「もう一度」を押してください",
    ),
    Failure.REVERT_FAILED: FailureMessage(
        "Windows に戻せませんでした",
        "「Windows に戻す」を押してください。"
        "だめなら PC を再起動してから、README の手順で戻してください",
    ),
    Failure.EARPHONE_NO_KEY: FailureMessage(
        "イヤホンの鍵が Windows に見つかりませんでした",
        "Windows の Bluetooth の設定でイヤホンをペアリングしてから、もう一度選んでください",
    ),
    Failure.BT_IN_USE: FailureMessage(
        "Windows が Bluetooth の機器を使っていて、切り替えられませんでした",
        "Bluetooth のスピーカーやイヤホンを Windows の設定で切断してから、"
        "「もう一度」を押してください",
    ),
}


def message_for(failure: Failure) -> FailureMessage:
    """失敗の種類に対応する文言を返す。"""
    return MESSAGES[failure]


class RelayNotice(Enum):
    """イヤホンへの中継をやめて、PC の既定の出し先で鳴らしている理由（06 の 3.5・#59）。

    失敗ではない（ゲーム機との接続は続く）ので、Failure とは分ける。
    """

    NO_KEY = auto()  # イヤホンの鍵が Windows にない・読めない
    CONNECT_FAILED = auto()  # イヤホンにつながらない（電源が切れている・ケースの中・受け口がない）
    LOST = auto()  # 中継の途中でイヤホンが切れた
    SEND_FAILED = auto()  # イヤホンへ音を送れない


_FALLBACK = "PC の既定の出し先で鳴らしています"

NOTICES: dict[RelayNotice, FailureMessage] = {
    RelayNotice.NO_KEY: FailureMessage(
        f"イヤホンの鍵が Windows に見つからないため、{_FALLBACK}",
        "Windows の Bluetooth の設定でイヤホンをペアリングしてから、停止して開始し直してください",
    ),
    RelayNotice.CONNECT_FAILED: FailureMessage(
        f"イヤホンにつながらないため、{_FALLBACK}",
        "イヤホンをケースから出して電源を入れ、停止して開始し直してください",
    ),
    RelayNotice.LOST: FailureMessage(
        f"イヤホンが切れたため、{_FALLBACK}",
        "イヤホンで聞くには、イヤホンの電源を入れてから、停止して開始し直してください",
    ),
    RelayNotice.SEND_FAILED: FailureMessage(
        f"イヤホンへ音を送れないため、{_FALLBACK}",
        "イヤホンで聞くには、停止して開始し直してください",
    ),
}


def notice_for(notice: RelayNotice) -> FailureMessage:
    """中継をやめた理由に対応する文言を返す。"""
    return NOTICES[notice]
