
import os
import re
import json
import requests
from pathlib import Path
from datetime import datetime, timezone

from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError


# ==================================================
# 1. 活動設定：只監控高雄場
# ==================================================

EVENT_NAME = "上山 - 如夢石 發片專場"

EVENT_URL = (
    "https://ticketplus.com.tw/activity/"
    "93f0294bb30cb257a989740daa6be6b0"
)

SESSION_DATE = "2027/01/30"
SESSION_TIME = "19:00"

# 以場地名稱辨識高雄場
VENUE_KEYWORDS = [
    "後台 Backstage Live",
    "Backstage Live",
    "後台",
]

# 判斷售票狀態的文字
SOLD_OUT_WORDS = [
    "已售完",
    "售完",
    "票券售完",
    "完售",
    "無票",
]

AVAILABLE_WORDS = [
    "立即購票",
    "立即訂購",
    "選擇票種",
    "我要購票",
    "購票",
]

STATE_FILE = Path("state.json")
DEBUG_TEXT = Path("debug.txt")
DEBUG_IMAGE = Path("debug.png")


# ==================================================
# 2. LINE 設定
# ==================================================

LINE_CHANNEL_ACCESS_TOKEN = os.getenv(
    "LINE_CHANNEL_ACCESS_TOKEN", ""
)

LINE_USER_ID = os.getenv("LINE_USER_ID", "")


# ==================================================
# 3. 輔助功能
# ==================================================

def log(message):
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{now}] {message}")


def save_debug_text(content):
    DEBUG_TEXT.write_text(content, encoding="utf-8")


def load_state():
    if not STATE_FILE.exists():
        return {"available": None}

    try:
        return json.loads(
            STATE_FILE.read_text(encoding="utf-8")
        )
    except Exception:
        return {"available": None}


def save_state(state):
    STATE_FILE.write_text(
        json.dumps(state, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )


# ==================================================
# 4. LINE 推播
# ==================================================

def send_line_message(message):
    if not LINE_CHANNEL_ACCESS_TOKEN or not LINE_USER_ID:
        log("LINE 設定不完整，無法推播。")
        return False

    url = "https://api.line.me/v2/bot/message/push"

    headers = {
        "Authorization": (
            f"Bearer {LINE_CHANNEL_ACCESS_TOKEN}"
        ),
        "Content-Type": "application/json",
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

    try:
        response = requests.post(
            url,
            headers=headers,
            json=payload,
            timeout=20
        )

        if response.status_code == 200:
            log("LINE 通知成功。")
            return True

        log(
            "LINE 通知失敗："
            f"{response.status_code} {response.text}"
        )
        return False

    except requests.RequestException as error:
        log(f"LINE 連線錯誤：{error}")
        return False


# ==================================================
# 5. 尋找指定高雄場次
# ==================================================

def find_session_block(page):
    """
    尋找同一個 HTML 區塊內同時包含：
    1. 指定日期
    2. 指定時間
    3. 指定場地

    避免把其他場次誤認成高雄場。
    """

    result = page.evaluate(
        """
        ({date, time, venues}) => {
            const normalize = (s) =>
                (s || "").replace(/\\\\s+/g, " ").trim();

            const dateVariants = [
                date,
                date.replaceAll("/", "-"),
                date.replaceAll("/", "."),
                "1/30",
                "01/30"
            ];

            const elements = Array.from(
                document.querySelectorAll("body *")
            );

            const candidates = [];

            for (const el of elements) {
                const text = normalize(el.innerText);

                if (!text) continue;

                if (text.length > 2500) continue;

                const hasDate = dateVariants.some(
                    d => text.includes(d)
                );

                const hasTime = text.includes(time);

                const hasVenue = venues.some(
                    v => text.toLowerCase().includes(v.toLowerCase())
                );

                if (hasDate && hasTime && hasVenue) {
                    candidates.push({
                        text: text,
                        length: text.length,
                        tag: el.tagName,
                        className:
                            typeof el.className === "string"
                            ? el.className
                            : ""
                    });
                }
            }

            candidates.sort(
                (a, b) => a.length - b.length
            );

            if (candidates.length === 0) {
                return {
                    found: false,
                    text: "",
                    candidates: []
                };
            }

            return {
                found: true,
                text: candidates[0].text,
                tag: candidates[0].tag,
                className: candidates[0].className,
                candidates: candidates.slice(0, 5)
            };
        }
        """,
        {
            "date": SESSION_DATE,
            "time": SESSION_TIME,
            "venues": VENUE_KEYWORDS,
        }
    )

    return result


# ==================================================
# 6. 判斷場次是否有票
# ==================================================

def check_ticket_status(block_text):
    text = block_text.replace(" ", "")

    # 售完優先判斷，避免把其他文字誤認成有票
    for word in SOLD_OUT_WORDS:
        if word.replace(" ", "") in text:
            return "sold_out"

    for word in AVAILABLE_WORDS:
        if word.replace(" ", "") in text:
            return "available"

    return "unknown"


# ==================================================
# 7. 主監控流程
# ==================================================

def main():

    log("開始監控 Ticket Plus 活動。")
    log(f"活動：{EVENT_NAME}")
    log(f"指定日期：{SESSION_DATE}")
    log(f"指定時間：{SESSION_TIME}")
    log(f"指定場地：{VENUE_KEYWORDS}")

    with sync_playwright() as p:

        browser = p.chromium.launch(
            headless=True
        )

        page = browser.new_page(
            viewport={
                "width": 1440,
                "height": 1000
            },
            locale="zh-TW"
        )

        try:
            page.goto(
                EVENT_URL,
                wait_until="domcontentloaded",
                timeout=60000
            )

            try:
                page.wait_for_load_state(
                    "networkidle",
                    timeout=15000
                )
            except PlaywrightTimeoutError:
                log("網頁仍有背景連線，繼續檢查。")

            page.wait_for_timeout(5000)

            # 保存網頁截圖及文字，供第一次測試使用
            page.screenshot(
                path=str(DEBUG_IMAGE),
                full_page=True
            )

            page_text = page.locator("body").inner_text()

            save_debug_text(
                "活動網址：\n"
                + EVENT_URL
                + "\n\n完整網頁文字：\n"
                + page_text
            )

            log("已取得網頁內容。")

            session = find_session_block(page)

            if not session["found"]:
                log("找不到同時符合日期、時間及場地的場次區塊。")
                log("本次狀態：unknown，不發送有票通知。")

                with open(DEBUG_TEXT, "a", encoding="utf-8") as f:
                    f.write(
                        "\n\n未找到指定場次。\n"
                        + json.dumps(
                            session,
                            ensure_ascii=False,
                            indent=2
                        )
                    )

                browser.close()
                return

            block_text = session["text"]

            log("已找到指定場次區塊。")
            log(f"場次內容：{block_text}")

            status = check_ticket_status(block_text)

            log(f"目前售票狀態：{status}")

            state = load_state()
            previous_status = state.get("available")

            if status == "available":

                if previous_status is not True:

                    message = (
                        "🎫 Ticket Plus 釋票提醒！\n\n"
                        f"活動：{EVENT_NAME}\n"
                        f"場次：高雄場\n"
                        f"日期：{SESSION_DATE}\n"
                        f"時間：{SESSION_TIME}\n"
                        "場地：後台 Backstage Live\n\n"
                        "活動頁面顯示購票相關文字，"
                        "請立即前往確認票況：\n"
                        f"{EVENT_URL}"
                    )

                    success = send_line_message(message)

                    if success:
                        state["available"] = True
                        state["last_notification"] = (
                            datetime.now(timezone.utc).isoformat()
                        )
                        save_state(state)

                else:
                    log("高雄場仍顯示可購票，已通知過，不重複推播。")

            elif status == "sold_out":

                state["available"] = False
                state["last_checked"] = (
                    datetime.now(timezone.utc).isoformat()
                )

                save_state(state)

                log("目前顯示售完。")

            else:
                log("無法從場次區塊確認售票狀態，不推播。")

        except Exception as error:

            log(f"監控發生錯誤：{error}")

            try:
                page.screenshot(
                    path=str(DEBUG_IMAGE),
                    full_page=True
                )
            except Exception:
                pass

            raise

        finally:
            browser.close()


if __name__ == "__main__":
    main()
