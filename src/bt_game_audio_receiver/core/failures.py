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
    EARPHONE_NO_KEY = auto()  # イヤホンの鍵が Windows にない（3.5）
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
