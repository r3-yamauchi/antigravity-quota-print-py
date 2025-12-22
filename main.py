import json
import re
import subprocess
import sys
from typing import List, Optional, Tuple

import requests

WARNING = 50
CRITICAL = 30

# Antigravity 拡張のローカル language_server に対してクォータ状況を引き出し、
# CLI で簡易的に残量を表示するスクリプト。
# WARNING/CRITICAL は残量のしきい値(%)で、色分けの基準として使う。

def run(cmd: str) -> str:
    # シェルコマンドを実行して標準出力を文字列で返すラッパー
    return subprocess.check_output(cmd, shell=True, text=True)


def detect_process() -> Tuple[int, int, str]:
    """language_server の PID・拡張ポート・CSRF トークンを返す。"""
    # language_server のプロセス行を `ps` から探し、引数に含まれる情報を拾う
    ps_out = run('ps -ww -eo pid,ppid,args | grep language_server | grep -v grep')
    for line in ps_out.splitlines():
        lower = line.lower()
        # Antigravity 拡張の行だけを対象にする (別の language_server を除外)
        if '--app_data_dir antigravity' not in lower and 'antigravity' not in lower:
            continue
        pid_match = re.match(r'\s*(\d+)\s+\d+\s+(.*)', line)
        if not pid_match:
            continue
        pid = int(pid_match.group(1))
        cmdline = pid_match.group(2)
        # extension_server_port と csrf_token は引数から拾う
        port_match = re.search(r'--extension_server_port[=\s]+(\d+)', cmdline)
        token_match = re.search(r'--csrf_token[=\s]+([a-f0-9-]+)', cmdline, re.I)
        if token_match:
            extension_port = int(port_match.group(1)) if port_match else 0
            csrf = token_match.group(1)
            return pid, extension_port, csrf
    # 見つからなかった場合は明示的に例外を投げる
    raise RuntimeError('language_server not found or csrf_token missing')


def list_ports(pid: int) -> List[int]:
    """lsof を使って PID の LISTEN ポートを列挙する (127.0.0.1 のみ)。"""
    # lsof で失敗した場合は別コマンドを使うよう促す
    try:
        out = run(f'lsof -Pan -p {pid} -i 2>/dev/null')
    except subprocess.CalledProcessError as exc:
        raise RuntimeError('lsof failed; try ss/netstat or run with sudo') from exc
    ports = set()
    for line in out.splitlines():
        match = re.search(r'127\.0\.0\.1:(\d+).*\(LISTEN\)', line)
        if match:
            ports.add(int(match.group(1)))
    return sorted(ports)


def probe_port(port: int, csrf: str) -> bool:
    # 指定ポートで言語サーバ API が応答するかを簡易ヘルスチェックする
    # verify=False で自己署名証明書でも通す (ローカル接続前提)
    url = f'https://127.0.0.1:{port}/exa.language_server_pb.LanguageServerService/GetUnleashData'
    body = {'context': {'properties': {'ide': 'antigravity'}}}
    try:
        resp = requests.post(
            url,
            json=body,
            headers={
                'Connect-Protocol-Version': '1',
                'X-Codeium-Csrf-Token': csrf,
            },
            timeout=2,
            verify=False,
        )
        return resp.status_code == 200
    except requests.RequestException:
        return False


def pick_connect_port(ports: List[int], csrf: str) -> Optional[int]:
    # 候補ポートを順に叩き、応答した最初のポートを返す
    # 見つからなければ None を返し、後続で拡張ポートにフォールバックする
    for port in ports:
        if probe_port(port, csrf):
            return port
    return None


def fetch_snapshot(port: int, csrf: str):
    """GetCommandModelConfigs を呼び出してモデルごとのクォータを返す。"""
    # 言語サーバのクォータ情報 API を叩き、モデルごとの残量(%)をリスト化する
    url = f'https://127.0.0.1:{port}/exa.language_server_pb.LanguageServerService/GetCommandModelConfigs'
    body = {
        'metadata': {
            'ideName': 'antigravity',
            'extensionName': 'antigravity',
            'locale': 'en',
        }
    }
    resp = requests.post(
        url,
        json=body,
        headers={
            'Content-Type': 'application/json',
            'Connect-Protocol-Version': '1',
            'X-Codeium-Csrf-Token': csrf,
        },
        timeout=5,
        verify=False,
    )
    resp.raise_for_status()
    payload = resp.json()
    models = []
    for cfg in payload.get('clientModelConfigs', []):
        quota = cfg.get('quotaInfo') or {}
        frac = quota.get('remainingFraction')
        if frac is None:
            continue
        # remainingFraction(0-1) をパーセンテージに変換し、0-100 の範囲にクリップする
        pct = max(0.0, min(100.0, float(frac) * 100.0))
        models.append({'label': cfg.get('label', 'Unknown'), 'remaining': pct})
    return models


def indicator(pct: float) -> str:
    # 残量に応じて信号色の絵文字を決定する
    # CRITICAL/WARNING は上の定数を参照
    if pct <= 0:
        return '⚫'
    if pct <= CRITICAL:
        return '🔴'
    if pct <= WARNING:
        return '🟡'
    return '🟢'


def progress_bar(pct: float) -> str:
    # 簡易プログレスバー (8 マス) を作成する
    # round で四捨五入し、端数も見やすく表現する
    total = 8
    filled = round(max(0.0, min(100.0, pct)) / 100 * total)
    return '█' * filled + '░' * (total - filled)


def build_status_text(models) -> str:
    # モデルごとに残量インジケータとプログレスバーを並べた文字列を組み立てる
    # インラインで % 表示も付け、全モデルを一行で見られるようにする
    parts = []
    for model in models:
        pct = float(model['remaining'])
        parts.append(f"{indicator(pct)} {model['label']}: {progress_bar(pct)} {pct:.1f}%")
    return '  '.join(parts) if parts else '取得失敗'


def main() -> int:
    # language_server プロセスを探し、ポート選定 → API 取得 → 表示までの一連フロー
    # 途中で失敗した場合はエラーメッセージを出しつつ非ゼロで終了する
    try:
        pid, extension_port, csrf = detect_process()
        # language_server プロセスが使っている LISTEN ポートを調査
        ports = list_ports(pid)
        # API 応答があるポートを優先し、無ければ拡張ポートで試す
        connect_port = pick_connect_port(ports, csrf) or extension_port
        if not connect_port:
            raise RuntimeError('API port not found')
        # モデルのクォータスナップショットを取得し、整形して出力
        models = fetch_snapshot(connect_port, csrf)
        print(build_status_text(models))
        return 0
    except Exception as exc:  # pylint: disable=broad-except
        print(f'Error: {exc}', file=sys.stderr)
        return 1


def cli() -> None:
    # ローカル自己署名証明書に対して警告を出さないようにする
    requests.packages.urllib3.disable_warnings()
    raise SystemExit(main())


if __name__ == '__main__':
    cli()
