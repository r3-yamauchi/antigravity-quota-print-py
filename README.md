# antigravity-quota-print-py

本リポジトリは https://github.com/wusimpl/AntigravityQuotaWatcher の内容を生成 AI に解析させ Python で再実装したものです。

Antigravity の language_server からクォータ情報を取得し、モデル別の残量を簡潔に表示します。

[![Ask DeepWiki](https://deepwiki.com/badge.svg)](https://deepwiki.com/r3-yamauchi/antigravity-quota-print-py)

## 前提条件

- uv
- Python 3.11 以上
- `requests` がインストールされていること
- Antigravity のターミナルで実行すること （Antigravity の language_server がローカルで稼働していること）

## 使い方

```bash
uvx --from git+https://github.com/r3-yamauchi/antigravity-quota-print-py main
# または
uvx --from git+https://github.com/r3-yamauchi/antigravity-quota-print-py antigravity-quota-print
```

またはローカルにダウンロードしたうえで

```bash
uv run main.py
```

成功すると、モデル名ごとにインジケータ・プログレスバー・残量(%)が 1 行で表示されます。

## 動作概要

- `ps` で language_server プロセスを検出し、起動引数から拡張ポートと CSRF トークンを取得します。
- `lsof` でプロセスの LISTEN ポートを調べ、API に応答するポートを探します。
- `GetCommandModelConfigs` API を呼び出し、`remainingFraction` をパーセンテージに変換して表示します。
- 残量が 50% 以下で黄色、30% 以下で赤色のインジケータが表示されます。

## 注意事項

- ローカルの自己署名証明書を許容するため、HTTPS リクエストで証明書検証を無効化しています。
- ポート検出には `lsof` を利用しています。環境によっては `ss` や `netstat` などに置き換える必要がある場合があります。
