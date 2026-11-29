"""
M3U Scraper & Stream Updater (Professional Grade)
Fitur:
1. Pengecekan status stream lokal (id.m3u) & upstream (iptv-org).
2. Deduplikasi channel berdasarkan URL stream.
3. Auto-Categorize cerdas (mengidentifikasi News, Religious, Kids, Regional, Entertainment, Culture, Sports, dll).
4. Normalisasi format tag EXTINF sesuai standar industri (#EXTINF:-1 tvg-id="..." tvg-logo="..." group-title="...").
5. Penyertaan EPG Link (url-tvg) di header playlist agar jadwal TV otomatis muncul di IPTV player.
6. Penanganan custom headers (http-user-agent, http-referrer) secara utuh.
"""

import re
import os
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Tuple

EPG_URLS = "https://iptv-org.github.io/epg/guides/id.xml,https://raw.githubusercontent.com/AqFad2811/epg/main/singapore.xml"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept": "*/*"
}

# Kamus kata kunci untuk auto-kategorisasi cerdas
CATEGORY_RULES = [
    ("News", [
        "news", "berita", "cnn", "cnbc", "kompas", "tvone", "lingkar", "metro", "inews", "bbc"
    ]),
    ("Religious", [
        "islam", "quran", "sunnah", "dakwah", "madani", "al-bahjah", "nabawi", "ewtn", "dhamma",
        "buddha", "church", "kristen", "christian", "katolik", "angel tv", "ashiil", "ahsan",
        "dmi", "i am channel", "naajiya", "tawaf", "mqtv", "assunnah", "rodja", "surau"
    ]),
    ("Kids", [
        "kids", "kartun", "anak", "animation", "groovia", "zarok", "vtv", "disney", "nickelodeon",
        "baby", "cartoon", "junior", "animax"
    ]),
    ("Sports", [
        "sport", "bola", "football", "soccer", "champions", "arena", "beinsport", "golf", "fight"
    ]),
    ("Education", [
        "education", "edukasi", "ugtv", "belajar", "kampus", "universitas", "sekolah", "vokasi"
    ]),
    ("Culture", [
        "culture", "budaya", "indonesiana", "salira", "nusantara", "adat", "heritage"
    ]),
    ("Business", [
        "business", "bisnis", "idx", "ekonomi", "finance", "market"
    ]),
    ("Entertainment", [
        "entertainment", "ficom", "cinema", "movie", "film", "hiburan", "drama", "series", "music", "musik"
    ]),
    ("Legislative", [
        "legislative", "dpr", "mpr", "mbg", "parlemen", "komisi"
    ]),
    ("Regional", [
        "tvri", "bandung", "banten", "bungo", "duta", "dhoho", "jogja", "jitv", "madu tv",
        "tabalong", "rinjani", "surabaya", "bali", "medan", "makassar", "palembang", "padang",
        "semarang", "solo", "riau", "aceh", "papua", "lampung", "kalsel", "kaltim", "kalbar",
        "sulsel", "sulut", "sulbar", "sulteng", "ntb", "ntt", "maluku", "jatim", "jateng", "jabar"
    ])
]

def auto_categorize(tvg_id: str, title: str, current_group: str) -> str:
    """Menentukan kategori channel secara cerdas berdasarkan group asli, tvg-id, dan nama channel."""
    clean_group = (current_group or "").strip()
    
    # Jika group sudah valid (bukan kosong atau 'Undefined'), dan bukan 'General', pertahankan / rapikan
    if clean_group and clean_group.lower() not in ["undefined", "general"]:
        return clean_group

    text_to_check = f"{tvg_id} {title}".lower()

    for category, keywords in CATEGORY_RULES:
        for kw in keywords:
            if re.search(r'\b' + re.escape(kw) + r'\b', text_to_check):
                return category

    return "General" if not clean_group or clean_group.lower() == "undefined" else clean_group

def extract_channel_info(meta_line: str) -> Tuple[str, str, str, str, str]:
    """
    Ekstrak (tvg_id, tvg_logo, group, title, extra_attrs) dari baris EXTINF.
    Menjaga atribut custom seperti http-user-agent, http-referrer.
    """
    tvg_id = ""
    tvg_logo = ""
    group = "General"
    title = ""

    id_match = re.search(r'tvg-id="([^"]*)"', meta_line)
    if id_match:
        tvg_id = id_match.group(1)

    logo_match = re.search(r'tvg-logo="([^"]*)"', meta_line)
    if logo_match:
        tvg_logo = logo_match.group(1)

    group_match = re.search(r'group-title="([^"]*)"', meta_line)
    if group_match:
        group = group_match.group(1)

    # Ekstrak extra headers (misal: http-user-agent, http-referrer)
    extra_parts = []
    ua_match = re.search(r'(http-user-agent="[^"]*")', meta_line)
    if ua_match:
        extra_parts.append(ua_match.group(1))

    ref_match = re.search(r'(http-referrer="[^"]*")', meta_line)
    if ref_match:
        extra_parts.append(ref_match.group(1))

    extra_attrs = " ".join(extra_parts)

    if "," in meta_line:
        title = meta_line.split(",")[-1].strip()
    else:
        title = tvg_id or "Unknown Channel"

    return tvg_id, tvg_logo, group, title, extra_attrs

def normalize_meta(tvg_id: str, tvg_logo: str, group: str, title: str, extra_attrs: str = "") -> str:
    """Membangun baris EXTINF standar profesional dengan format seragam #EXTINF:-1."""
    parts = ["#EXTINF:-1"]
    if tvg_id:
        parts.append(f'tvg-id="{tvg_id}"')
    if tvg_logo:
        parts.append(f'tvg-logo="{tvg_logo}"')
    if extra_attrs:
        parts.append(extra_attrs)
    if group:
        parts.append(f'group-title="{group}"')

    header = " ".join(parts)
    return f"{header},{title}"

def parse_m3u(file_path: str) -> List[Dict[str, str]]:
    """Parse file M3U ke dalam list dictionary channel."""
    channels = []
    if not os.path.exists(file_path):
        return channels

    current_meta = None
    current_vlc_opts: List[str] = []
    with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            if line.startswith("#EXTINF"):
                current_meta = line
                current_vlc_opts = []
            elif line.startswith("#EXTVLCOPT:") and current_meta:
                current_vlc_opts.append(line)
            elif line.startswith("#"):
                continue
            elif current_meta:
                channels.append({
                    "meta": current_meta,
                    "vlc_opts": current_vlc_opts,
                    "url": line
                })
                current_meta = None
                current_vlc_opts = []
    return channels

def check_stream_active(channel: Dict[str, str], timeout: int = 4) -> Tuple[Dict[str, str], bool]:
    """Cek apakah stream aktif dengan HEAD request diikuti GET fallback."""
    url = channel["url"]
    try:
        resp = requests.head(url, headers=HEADERS, timeout=timeout, allow_redirects=True)
        if resp.status_code in [200, 301, 302]:
            return channel, True
        if resp.status_code in [403, 405, 400]:
            with requests.get(url, headers=HEADERS, timeout=timeout, stream=True) as stream_resp:
                if stream_resp.status_code == 200:
                    return channel, True
    except Exception:
        pass
    return channel, False

def fetch_upstream_channels(country_code: str = "id") -> List[Dict[str, str]]:
    """Mengambil playlist terupdate dari upstream open-source IPTV."""
    upstream_url = f"https://iptv-org.github.io/iptv/countries/{country_code}.m3u"
    print(f"[*] Mengambil stream terupdate untuk '{country_code}' dari upstream {upstream_url}...")
    try:
        resp = requests.get(upstream_url, headers=HEADERS, timeout=12)
        if resp.status_code == 200:
            lines = resp.text.splitlines()
            upstream_channels = []
            curr_meta = None
            curr_vlc_opts: List[str] = []
            for line in lines:
                line = line.strip()
                if line.startswith("#EXTINF"):
                    curr_meta = line
                    curr_vlc_opts = []
                elif line.startswith("#EXTVLCOPT:") and curr_meta:
                    curr_vlc_opts.append(line)
                elif curr_meta and not line.startswith("#") and line:
                    upstream_channels.append({
                        "meta": curr_meta,
                        "vlc_opts": curr_vlc_opts,
                        "url": line
                    })
                    curr_meta = None
                    curr_vlc_opts = []
            print(f"[+] Ditemukan {len(upstream_channels)} channel dari upstream.")
            return upstream_channels
    except Exception as e:
        print(f"[-] Gagal mengambil upstream: {e}")
    return []

def save_m3u(file_path: str, channels: List[Dict[str, str]]):
    """Menyimpan list channel ke file M3U terstandar, rapi, dan terkategori otomatis."""
    groups: Dict[str, List[Dict[str, str]]] = {}

    for ch in channels:
        tvg_id, tvg_logo, raw_group, title, extra_attrs = extract_channel_info(ch["meta"])
        
        # Auto-kategorisasi cerdas
        final_group = auto_categorize(tvg_id, title, raw_group)
        
        # Buat ulang baris meta berstandar #EXTINF:-1 rapi
        clean_meta = normalize_meta(tvg_id, tvg_logo, final_group, title, extra_attrs)
        
        if final_group not in groups:
            groups[final_group] = []
        groups[final_group].append({
            "meta": clean_meta,
            "vlc_opts": ch.get("vlc_opts", []),
            "url": ch["url"]
        })

    with open(file_path, "w", encoding="utf-8") as f:
        # Header M3U standar lengkap dengan sumber EPG jadwal TV
        f.write(f'#EXTM3U url-tvg="{EPG_URLS}"\n')
        
        for grp_name in sorted(groups.keys()):
            ch_list = groups[grp_name]
            f.write(f"\n# {grp_name}\n")
            for ch in ch_list:
                f.write(f"{ch['meta']}\n")
                for opt in ch.get("vlc_opts", []):
                    f.write(f"{opt}\n")
                f.write(f"{ch['url']}\n")

    print(f"\n[+] Berhasil disimpan ke {file_path}")
    print(f"[+] Total: {len(channels)} channel aktif terorganisir ke {len(groups)} kategori:")
    for grp_name, ch_list in sorted(groups.items()):
        print(f"    - {grp_name}: {len(ch_list)} channel")

def update_playlist(input_m3u: str, country_code: str = "id", max_workers: int = 15):
    print("=== M3U STREAM AUTO-UPDATER & SCRAPER (PRO) ===")
    
    # 1. Baca lokal
    local_channels = parse_m3u(input_m3u)
    print(f"[*] Channel lokal ditemukan: {len(local_channels)}")

    # 2. Ambil upstream
    upstream_channels = fetch_upstream_channels(country_code)

    # 3. Gabungkan kandidat (deduplikasi berdasarkan URL)
    candidates = []
    seen_urls = set()

    for ch in local_channels:
        url = ch["url"].strip()
        if url not in seen_urls:
            seen_urls.add(url)
            candidates.append(ch)

    for ch in upstream_channels:
        url = ch["url"].strip()
        if url not in seen_urls:
            seen_urls.add(url)
            candidates.append(ch)

    print(f"[*] Total channel unik yang akan divalidasi: {len(candidates)}")
    print(f"[*] Menjalankan validasi aktif/tidaknya stream (multi-threading: {max_workers})...")

    active_channels = []
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = [executor.submit(check_stream_active, ch) for ch in candidates]
        done_count = 0
        for future in as_completed(futures):
            ch, is_active = future.result()
            done_count += 1
            if is_active:
                active_channels.append(ch)
            if done_count % 15 == 0 or done_count == len(candidates):
                print(f"    Progress: {done_count}/{len(candidates)} dicek, aktif saat ini: {len(active_channels)}")

    # 4. Tulis hasil (jangan timpa playlist lama jika semua cek gagal)
    if not active_channels:
        print("[!] Tidak ada channel aktif terdeteksi, mempertahankan file lama agar tidak kosong.")
        return
    save_m3u(input_m3u, active_channels)

if __name__ == "__main__":
    import sys
    targets = [("id.m3u", "id")]
    if len(sys.argv) > 2:
        targets = [(sys.argv[1], sys.argv[2])]
    elif len(sys.argv) == 2:
        targets = [(sys.argv[1], "id")]

    for m3u_file, c_code in targets:
        if os.path.exists(m3u_file):
            update_playlist(m3u_file, c_code)
