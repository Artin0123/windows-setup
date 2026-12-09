"""呼叫 exiftool 取得圖片中繼資料 JSON。"""
import os
import subprocess


def run_exiftool(target, base_dir, timeout=30.0):
    """執行 exiftool -j -G1 -fast -charset UTF8 <target>。
    回傳 (raw_json, error_message)；成功時 error_message 為 None。
    """
    et_local = os.path.join(base_dir, "exiftool.exe")
    exe = et_local if os.path.isfile(et_local) else "exiftool"
    try:
        res = subprocess.run(
            [exe, "-j", "-G1", "-fast", "-charset", "UTF8", target],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        return None, "exiftool 沒有在 30 秒內完成，已中止。"
    except OSError:
        return None, "無法啟動 exiftool。請安裝 ExifTool 並加入 PATH，或在程式同目錄放置 exiftool.exe。"

    raw_json = res.stdout or ""
    if not raw_json.strip():
        return None, "exiftool 沒有輸出（可能是未支援的檔案格式）。"
    return raw_json, None
