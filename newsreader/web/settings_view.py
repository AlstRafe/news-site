"""The settings page: provider choice, API keys (stored in the OS credential store), connection.

API keys are written to the credential store and never echoed back or logged; the page
only shows whether each one is set.
"""

from __future__ import annotations

import os

from flask import current_app, render_template, request

from newsreader import i18n, paths
from newsreader.services.cache import monthly_translation_usage
from newsreader.services.settings import (
    SECRET_NAMES,
    STORY_DAILY_RANGE,
    SecretStoreError,
    configured_secrets,
    delete_secret,
    get_settings,
    get_story_settings,
    glossary,
    remove_glossary_entry,
    save_glossary_entry,
    save_library_dir,
    save_settings,
    save_start_at_logon,
    save_story_settings,
    save_topic,
    save_translation_source,
    set_secret,
    start_at_logon,
    topics,
    validate_library_dir,
    validate_network_settings,
)
from newsreader.web.pages import page_target
from newsreader.web.routing import Routes
from newsreader.web.security import DEFAULT_BIND_HOST, DEFAULT_PORT, csrf_token

routes = Routes()


def _story_daily(raw: str) -> int:
    """Accept "8000", "8,000" or full-width digits; anything else (or out of range) is a ValueError."""
    low, high = STORY_DAILY_RANGE
    text = raw.strip().translate(str.maketrans("０１２３４５６７８９", "0123456789")).replace(",", "").replace("，", "")
    if not text.isdecimal() or not low <= int(text) <= high:
        raise ValueError(
            i18n.text(
                "見出し英訳の 1 日の上限は {low}〜{high} 文字で指定してください。", low=f"{low:,}", high=f"{high:,}"
            )
        )
    return int(text)


def _position(action: str) -> int:
    """The list position in an action such as "remove_topic:2"; -1 (no such item) when it is not a number."""
    number = action.split(":", 1)[1]
    return int(number) if number.isdecimal() else -1


@routes.route("/translation-settings", "translation_settings", methods=("GET", "POST"))
def translation_settings():
    message = ""
    error = ""
    issued_token = ""
    action = request.form.get("action", "") if request.method == "POST" else ""
    if action in ("issue_relay_token", "revoke_relay_tokens") or action.startswith(
        "revoke_token:"
    ):  # CSRF verified centrally
        from newsreader.services import relay

        if action.startswith("revoke_token:"):
            message = i18n.text("合言葉を無効にしました。") if relay.revoke(action.split(":", 1)[1]) else ""
            error = "" if message else i18n.text("その合言葉は見つかりませんでした。")
        elif action == "issue_relay_token":
            issued_token = relay.issue_token("テスト版")
            message = i18n.text("合言葉を発行しました。テスト版の設定画面（または配布物）に入れてください。")
        else:
            message = i18n.text("合言葉 {count} 件を無効にしました。", count=relay.revoke_all())
    elif action.startswith("remove_topic:"):  # 話題を追う (D-61)
        try:
            followed = topics()
            index = _position(action)
            if 0 <= index < len(followed):
                save_topic(followed[index], False)
                message = i18n.text("「{topic}」を追うのをやめました。", topic=followed[index])
        except ValueError as exc:
            error = i18n.text(str(exc))
    elif action == "add_glossary" or action.startswith("remove_glossary:"):  # 訳語の指定 (D-63)
        try:
            if action == "add_glossary":
                save_glossary_entry(
                    request.form.get("glossary_source", ""),
                    request.form.get("glossary_target", ""),
                    request.form.get("glossary_lang", ""),
                )
                message = i18n.text(
                    "訳語を登録しました。これからの翻訳で使います（訳し済みの文章は次に訳すときから）。"
                )
            else:
                remove_glossary_entry(_position(action))
                message = i18n.text("訳語の指定を外しました。")
        except ValueError as exc:
            error = i18n.text(str(exc))
    elif request.method == "POST":  # CSRF already verified centrally
        azure_region = request.form.get("azure_region", "").strip()
        network_bind_host = request.form.get("network_bind_host", "")
        network_port = request.form.get("network_port", "")
        try:
            network_bind_host, network_port = validate_network_settings(network_bind_host, network_port)
            # Forms from before the same-news section (or scripts) omit it: leave those settings alone.
            stories_form = "stories_daily_chars" in request.form
            stories_daily = _story_daily(request.form["stories_daily_chars"]) if stories_form else 0
            library_form = "library_dir" in request.form
            if library_form:
                validate_library_dir(request.form["library_dir"])
            secrets_to_save = {name: request.form.get(name, "").strip() for name in sorted(SECRET_NAMES)}
            for name, value in secrets_to_save.items():
                if request.form.get("remove_" + name) == "1":
                    delete_secret(name)
                elif value:
                    set_secret(name, value)
            save_settings(azure_region, network_bind_host, network_port)
            if "translation_source" in request.form:
                save_translation_source(request.form["translation_source"], request.form.get("relay_url", ""))
            if stories_form:
                save_story_settings(request.form.get("stories_enabled") == "1", stories_daily)
            if library_form:
                save_library_dir(request.form["library_dir"])
            if "start_at_logon_form" in request.form:
                save_start_at_logon(request.form.get("start_at_logon") == "1")
            # Enter in the 訳語 fields submits the whole form
            if request.form.get("glossary_source", "").strip() and request.form.get("glossary_target", "").strip():
                save_glossary_entry(
                    request.form["glossary_source"],
                    request.form["glossary_target"],
                    request.form.get("glossary_lang", ""),
                )
            message = i18n.text(
                "設定を保存しました。APIキーはこのPCの資格情報ストアに保存されています。接続IPまたはポートの変更はアプリ再起動後に反映されます。"
            )
            if action == "check_relay":
                from newsreader.services import relay

                try:
                    allowance = relay.ping()
                    left = max(0, allowance["daily_chars"] - allowance["used_today"])
                    message = i18n.text(
                        "設定を保存し、中継先に接続できました（今日あと {chars} 文字まで翻訳できます）。",
                        chars=f"{left:,}",
                    )
                except relay.RelayError as exc:
                    error = i18n.text("設定は保存しました。ただし{reason}", reason=i18n.text(str(exc)))
        except Exception as exc:
            # Never log the exception text: it could echo a submitted key.
            current_app.logger.warning("Could not save translation settings (%s)", type(exc).__name__)
            error = (
                i18n.text(str(exc))
                if isinstance(exc, ValueError)
                else i18n.text(
                    "設定を保存できませんでした。APIキーを確認し、Windows資格情報ストアが利用できる状態で再試行してください。"
                )
            )
    secret_store_error = ""
    try:
        secret_status = configured_secrets()
    except SecretStoreError:
        secret_status = {name: False for name in SECRET_NAMES}
        secret_store_error = i18n.text(
            "Windows資格情報ストアにアクセスできません。アプリを通常のWindowsユーザーとして起動し直してください。"
        )
    usage = monthly_translation_usage()
    azure = usage["providers"]["azure"]["metered_chars"]
    return render_template(
        "settings.html",
        settings=get_settings(),
        secrets=secret_status,
        story_settings=get_story_settings(),
        story_range=STORY_DAILY_RANGE,
        library_dir=paths.configured_library_dir(),
        start_at_logon=start_at_logon(),
        relay_tokens=_relay_tokens(),
        relay_usage=_relay_usage(),
        issued_token=issued_token,
        topics=topics(),
        glossary=glossary(),
        glossary_prefill={key: request.args.get(key, "")[:40] for key in ("gsrc", "gdst", "glang")},
        active_library=str(current_app.config["LIBRARY_ROOT"]),
        html_directory_env=bool(os.environ.get("HTML_DIRECTORY", "").strip()),
        secret_store_error=secret_store_error,
        csrf=csrf_token(),
        message=message,
        error=error,
        usage=usage,
        azure_free_limit=2_000_000,
        azure_used=min(azure, 2_000_000),
        first_run=request.args.get("first_run") == "1",
        active_bind_host=os.environ.get("NEWS_BIND_HOST", DEFAULT_BIND_HOST),
        active_port=os.environ.get("NEWS_PORT", str(DEFAULT_PORT)),
        page_target=page_target(),
    )


def _relay_tokens() -> list[dict]:
    from newsreader.services import relay

    return relay.tokens()


def _relay_usage() -> dict:
    from newsreader.services import relay

    return relay.usage_today()
