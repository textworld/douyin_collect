import os
import re
import json
import shutil
import requests
import gradio as gr

TMP_DIR = "./__pycache__"

HEADER = {
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) EdgiOS/121.0.2277.107 Version/17.0 Mobile/15E148 Safari/604.1"
}


ZH2EN = {
    "请输入抖音视频分享短链接": "Please enter tiktok video sharing short link",
    "状态栏": "Status bar",
    "视频下载": "Download video",
    "抖音无水印视频解析": "Tiktok Video Downloader without Watermark",
}


def rm_dir(dirpath: str):
    if os.path.exists(dirpath):
        shutil.rmtree(dirpath)


def clean_dir(dirpath: str):
    rm_dir(dirpath)
    os.makedirs(dirpath)


def extract_fst_url(text):
    url_pattern = r'(https?://[^\s"]+)'
    match = re.search(url_pattern, text)
    if match:
        return match.group(1)
    else:
        return None


def get_video_url(share_url):
    response = requests.get(share_url, headers=HEADER)
    video_id = response.url.split("?")[0].strip("/").split("/")[-1]
    share_url = f"https://www.iesdouyin.com/share/video/{video_id}"
    response = requests.get(share_url, headers=HEADER)
    response.raise_for_status()
    # 使用正则表达式提取视频信息
    pattern = re.compile(
        pattern=r"window\._ROUTER_DATA\s*=\s*(.*?)</script>",
        flags=re.DOTALL,
    )
    find_res = pattern.search(response.text)
    if not find_res or not find_res.group(1):
        raise ValueError("parse video json info from html fail")

    json_data = json.loads(find_res.group(1).strip())
    data = json_data["loaderData"]["video_(id)/page"]["videoInfoRes"]["item_list"][0]
    # 获取无水印视频链接
    video_url = data["video"]["play_addr"]["url_list"][0].replace("playwm", "play")
    return video_url, video_id


def download_video(video_url: str, save_path: str):
    response = requests.get(video_url, headers=HEADER, stream=True)
    response.raise_for_status()
    # 保存视频到本地
    with open(save_path, "wb") as f:
        for chunk in response.iter_content(chunk_size=8192):
            f.write(chunk)

    print(f"视频已下载到 {save_path}")
    return save_path


# outer func
def infer(share_info: str, cache=f"{TMP_DIR}/tiktok"):
    status = "Success"
    video = None
    try:
        if not share_info:
            raise ValueError("视频分享链接为空!")

        share_url = extract_fst_url(share_info)
        if not share_url:
            raise ValueError("请输入有效的视频分享链接!")

        video_url, video_id = get_video_url(share_url)
        clean_dir(cache)
        video = download_video(video_url, f"{cache}/{video_id}.mp4")

    except Exception as e:
        status = f"视频解析失败: {e}"

    return status, video


if __name__ == "__main__":
    i18n = gr.I18n(
        zh={key: key for key in ZH2EN},
        en=ZH2EN,
    )
    gr.Interface(
        fn=infer,
        inputs=[
            gr.Textbox(
                label=i18n("请输入抖音视频分享短链接"),
                placeholder="https://v.douyin.com/*",
            )
        ],
        outputs=[
            gr.Textbox(label=i18n("状态栏"), buttons=["copy"]),
            gr.Video(label=i18n("视频下载"), buttons=["download"]),
        ],
        title=i18n("抖音无水印视频解析"),
        flagging_mode="never",
        examples=[
            "https://v.douyin.com/6BDPx7b91uQ",
            "4.38 ULJ:/ 06/12 s@E.UY 黑塔女士举世无双！# 大黑塔 # 黑塔 # 崩坏星穹铁道 # 再创世的凯歌 # 天才俱乐部  https://v.douyin.com/6BDPx7b91uQ/ 复制此链接，打开Dou音搜索，直接观看视频！",
        ],
        cache_examples=False,
    ).launch(i18n=i18n)
