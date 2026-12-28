
import os
import re
import json
import requests
from pathlib import Path
from playwright.sync_api import sync_playwright

# ====================================
# 1. 基本設定
# ====================================

EVENT_URL = os.environ["EVENT_URL"]
SESSION_KEYWORD = os.environ["SESSION_KEYWORD"].strip()

LINE_TOKEN = os.environ["LINE_CHANNEL_ACCESS_TOKEN"]
LINE_USER_ID = os.environ["LINE_USER_ID"]

STATE_FILE = Path("state.json")

# Ticket Plus 票況關鍵字
SOLD_WORDS = [
    "銷售一空",
    "已售完",
    "售完",
    "完售",
    "暫無票券",
    "已額滿"
]

NOT_OPEN_WORDS = [
    "尚未開賣",
    "未開賣",
    "即將開賣",
    "尚未開放"
]

AVAILABLE_WORDS = [
    "立即購買",
    "立即購票",
    "立即購",
    "尚有票",
    "選購"
]

# ====================================
# 2. LINE 通知
# ====================================

def send_line(message):

    url = "https://api.line.me/v2/bot/message/push"

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {LINE_TOKEN}"
    }

    payload = {
        "to": LINE_USER_ID,
        "messages": [
            {
                "type": "text",
                "text": message
            }
        ]
    }

    response = requests.post(
        url,
        headers=headers,
        json=payload,
        timeout=20
    )

    response.raise_for_status()

    print("LINE 通知成功")


# ====================================
# 3. 讀取上次票況
# ====================================

def read_state():

    if not STATE_FILE.exists():
        return "unknown"

    try:
        data = json.loads(
            STATE_FILE.read_text(encoding="utf-8")
        )

        return data.get("status", "unknown")

    except Exception:
        return "unknown"


# ====================================
# 4. 儲存票況
# ====================================

def save_state(status):

    data = {
        "status": status,
        "session": SESSION_KEYWORD
    }

    STATE_FILE.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )


# ====================================
# 5. Ticket Plus 網頁監控
# ====================================

def get_ticket_status():

    with sync_playwright() as p:

        browser = p.chromium.launch(
            headless=True
        )

        page = browser.new_page(
            locale="zh-TW"
        )

        try:

            page.goto(
                EVENT_URL,
                wait_until="domcontentloaded",
                timeout=60000
            )

            # 等待動態內容載入
            page.wait_for_timeout(8000)

            # Ticket Plus 場次列表
            selectors = [
                "#buyTicket .sesstion-item .row",
                "#buyTicket .session-item .row",
                "#buyTicket .row"
            ]

            rows = []

            for selector in selectors:

                locator = page.locator(selector)

                if locator.count() > 0:

                    rows = locator.all()
                    break

            if not rows:

                print("找不到場次列表")
                print(page.locator("body").inner_text()[:3000])

                raise RuntimeError(
                    "Ticket Plus 場次結構無法辨識"
                )

            matched_rows = []

            for row in rows:

                try:
                    text = row.inner_text(timeout=3000)
                    text = re.sub(r"\s+", " ", text).strip()

                    if SESSION_KEYWORD.lower() in text.lower():
                        matched_rows.append(text)

                except Exception:
                    continue

            if not matched_rows:

                print("找不到指定場次：", SESSION_KEYWORD)

                print("目前偵測到的場次：")

                for row in rows[:30]:

                    try:
                        print(
                            row.inner_text(timeout=2000)
                        )
                    except Exception:
                        pass

                raise RuntimeError(
                    "指定場次不存在或頁面結構已變更"
                )

            if len(matched_rows) > 1:

                raise RuntimeError(
                    "指定場次關鍵字匹配到多個場次，請使用更精確的日期或時間"
                )

            session_text = matched_rows[0]

            print("指定場次：", session_text)

            # 優先排除尚未開賣
            if any(
                word in session_text
                for word in NOT_OPEN_WORDS
            ):

                return "not_open", session_text

            # 判斷售完
            if any(
                word in session_text
                for word in SOLD_WORDS
            ):

                return "sold", session_text

            # 判斷有票候選訊號
            if any(
                word in session_text
                for word in AVAILABLE_WORDS
            ):

                return "available", session_text

            # 不確定就不通知
            return "unknown", session_text

        finally:

            browser.close()


# ====================================
# 6. 主程式
# ====================================

def main():

    print("開始監控 Ticket Plus")

    old_status = read_state()

    new_status, session_text = get_ticket_status()

    print("前次狀態：", old_status)
    print("最新狀態：", new_status)

    # 不確定時保留原本紀錄
    if new_status == "unknown":

        print("無法確認票況，不發送通知")
        return

    # 有票時通知
    if (
        new_status == "available"
        and old_status != "available"
    ):

        message = (
            "🎫 Ticket Plus 釋票通知！\n\n"
            "偵測到指定場次出現可購票訊號。\n\n"
            f"活動場次：{SESSION_KEYWORD}\n\n"
            f"票況：{session_text[:700]}\n\n"
            f"官方購票網址：\n{EVENT_URL}\n\n"
            "請立即前往官網確認實際票況！"
        )

        send_line(message)

    elif (
        new_status == "sold"
        and old_status == "available"
    ):

        print("場次已再次售完")

    elif new_status == "not_open":

        print("場次尚未開賣")

    save_state(new_status)

    print("監控完成")


if __name__ == "__main__":

    main()
