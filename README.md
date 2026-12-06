<div align="center">

# ▶ Social Media Studio

**Trình tải video/nhạc đa nền tảng tốc độ cao, cắt ghép Media, tạo lời Karaoke chạy màu từng chữ bằng AI & tự động cập nhật 24/7 cho Windows & Android.**

[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11%20%7C%20Android%207%2B-0ea5e9?style=for-the-badge)](https://github.com/tatkhang15/social-media-studio/releases/tag/latest)
[![Release](https://img.shields.io/github/v/release/tatkhang15/social-media-studio?label=Latest%20Release&color=ff3b5c&style=for-the-badge)](https://github.com/tatkhang15/social-media-studio/releases/tag/latest)
[![Themes](https://img.shields.io/badge/Themes-30%20Dark%20%26%20Light-a855f7?style=for-the-badge)](#-tính-năng-nổi-bật)
[![AI Engine](https://img.shields.io/badge/AI%20Karaoke-Whisper.cpp%20%2B%20FFmpeg-22c55e?style=for-the-badge)](#-studio-ai-karaoke--tự-tạo-phụ-đề)

[⬇ Tải ngay Windows EXE](https://github.com/tatkhang15/social-media-studio/releases/download/latest/SocialMediaStudio.exe) • [⬇ Tải ngay Android APK](https://github.com/tatkhang15/social-media-studio/releases/download/latest/SocialMediaStudio.apk) • [📦 Trang phát hành (Releases)](https://github.com/tatkhang15/social-media-studio/releases/tag/latest) • [📖 Hướng dẫn sử dụng](#-hướng-dẫn-cài-đặt--sử-dụng)

</div>

---

## 🌐 8 Nền tảng hỗ trợ

| Nền tảng | Hỗ trợ đường dẫn & tính năng chuyên biệt |
| :--- | :--- |
| **▶ YouTube** | Video 4K/2K/1080p, Shorts, MP3 320kbps kèm ảnh bìa, **tải nguyên Playlist**, **tự nhận diện Chapters / Mô tả / Quét bình luận ghim** |
| **📘 Facebook** | Reels, Watch, bài viết công khai, link chia sẻ **Facebook Lite** (`fb.watch`, `/share/r/`, `/share/v/`) |
| **♪ TikTok** | Video HD không logo, hỗ trợ mọi link rút gọn (`vt.tiktok.com`, `vm.tiktok.com`, `vn.tiktok.com`) |
| **📸 Instagram** | Reels, bài đăng video, link chia sẻ `/share/`, ảnh bìa HD |
| **𝕏 X / Twitter** | Video/GIF từ `x.com`, `twitter.com`, `fxtwitter.com`, `vxtwitter.com` |
| **@ Threads** | Bộ giải mã trực tiếp bài viết công khai (`threads.net` / `threads.com`) + fallback `yt-dlp` |
| **🔴 Reddit** | Video có âm thanh/không âm thanh, tự giải mã link chia sẻ mobile (`/s/`, `redd.it`, `v.redd.it`) |
| **🎞 GIF** | Tải trực tiếp ảnh động `.gif` từ **Tenor**, **GIPHY** hoặc đường dẫn `.gif` trực tiếp |

---

## ✨ Tính năng nổi bật

### ⚡ Tải siêu tốc & Bảo vệ tiến độ
- **Tăng tốc đa luồng:** Hỗ trợ tải song song **8 luồng HTTP Range** (PC) và **16 luồng `aria2c`** (YouTube trên Android), kèm **Local Turbo Range Proxy** giúp cắt chapter YouTube không bị bóp băng thông.
- **Chống mất dữ liệu khi rớt mạng:** Tự động lưu trạng thái và phần file đang tải (`.part` / `.chunks.json`). Có thể **Tạm dừng / Tiếp tục** hoặc tự tải tiếp khi mở lại app.
- **Đồng bộ tiếng – hình chuẩn xác & mượt GPU:** Tự động khớp mốc *keyframe* khi cắt tải và ưu tiên codec **H.264 (`avc1`)** (≤ 1080p) / **VP9** (2K/4K) để giải mã mượt bằng GPU, tránh trễ hình.
- **Tải hàng loạt nhiều link (`Nhiều link`):** Dán nhiều đường dẫn (mỗi dòng 1 link, trộn tự do 8 nền tảng) để đưa vào hàng đợi cùng lúc.
- **Tải phụ đề (`.srt` / `.vtt`):** Tải riêng hoặc tải kèm video theo ngôn ngữ (`vi`, `en`, `vi,en`), có trình đọc phụ đề ngay trong ứng dụng.
- **♻️ Bảo vệ chống tải trùng thông minh (PC & Android):** Ghi nhớ lịch sử tải và kiểm tra file còn tồn tại trong thư viện để cảnh báo ngay khi dán lại link đã tải (cho phép mở nhanh file cũ hoặc bấm **Vẫn tải lại**).
- **🍪 Hỗ trợ Cookies trình duyệt & `cookies.txt` (PC):** Cho phép chọn trực tiếp trình duyệt (*Firefox, Chrome, Edge, Brave, Opera*) hoặc dán/tải file Netscape `cookies.txt` để tải video cần đăng nhập / giới hạn tuổi.

### 🎧 Trình phát nhạc MP3 ngoại tuyến liên tục *(Windows & Android)*
- Thanh Mini Music Player nổi gọn ở đáy màn hình với nút **Phát tất cả MP3**, tự động chuyển bài liên tiếp không cần bấm mở từng file.
- Đầy đủ nút điều khiển **Trước / Phát-Dừng / Tiếp**, **Phát ngẫu nhiên (Shuffle)**, **Lặp danh sách / Lặp 1 bài**, và **thanh tua thời gian mượt mà**.

### 🎤 Studio AI Karaoke, Tách Beat & Tự tạo Phụ đề *(Windows)*
- **Tách giọng ca sĩ tạo nhạc Beat Karaoke 3 băng tần (`Vocal Remover`):** Triệt giọng hát ở dải trung tâm trong khi giữ nguyên bass (< 180 Hz) & treble (> 4 kHz), biến MV thường thành video Karaoke Beat thực thụ.
- **Chế độ `Chỉ tách giọng thành Beat` (dành riêng cho video đã có sẵn lời Karaoke):** Không vẽ thêm chữ đè lên hình, giữ nguyên luồng video gốc (`-c:v copy`) để xuất nhanh gấp 5 lần.
- **Tự phát hiện & nạp lời phụ đề `.srt`/`.vtt` có sẵn (0 giây):** Tự khớp các file phụ đề trong `downloads/subtitles/` để nạp thẳng vào trình chỉnh sửa lời mà không cần chờ AI nghe lại.
- **Nhận diện giọng nói & lời bài hát bằng AI cục bộ (`whisper.cpp`):** Tự nghe và căn mốc thời gian chính xác tới **từng chữ** (hỗ trợ Tiếng Việt, Tiếng Anh, Nhật, Hàn, Trung hoặc Tự động — mô hình `Tiny`, `Base`, `Small`).
- **Chạy màu chữ Karaoke từng từ như KTV (`\kf`):**
  - 4 chế độ: **Quét màu mượt từng chữ (`\kf`)**, **Đổi màu nổi bật từng chữ (`\k`)**, **Phụ đề thường đè cứng**, hoặc **Chỉ tách giọng thành Beat**.
  - 6 preset màu 1 chạm (*KTV Vàng, Neon Hồng, Cyber Xanh, Xanh Lá, Tím MV, Cam Hoàng Hôn*) + chọn màu tự do, cỡ chữ, vị trí (*Dưới / Giữa / Trên*), khung **xem trước chạy màu trực tiếp**.
  - Hỗ trợ cả **1-Click xuất ngay** lẫn **2 bước cho phép sửa chính tả lời trước khi ghép** + tự lưu kèm file `.srt`.

### ✂ Trình cắt Media tương tác *(Windows & Android)*
- Phát thử trực tiếp, chọn nhanh mốc bắt đầu/kết thúc theo khung hình đang phát.
- Cắt **MP4 → MP4**, tách đoạn **MP4 → MP3 (320 kbps)**, cắt **MP3 → MP3**, hoặc xuất đoạn video (≤ 30 giây) thành **ảnh động GIF** tối ưu bảng màu.

### 🎨 30 Giao diện màu sắc *(Windows & Android)*
- Gồm **24 theme tối / Neon / Luxury** (*Đêm Đỏ Thẫm, Đại Dương Đêm, Cyberpunk 2077, Vàng Đen Luxury, Đêm Tokyo, Dracula, Bắc Âu Nord, Ma Trận Xanh, Cực Quang...*) và **6 theme sáng / Pastel** (*Sáng Tuyết Trắng, Bầu Trời Xanh, Trà Xanh Matcha, Oải Hương Nhẹ, Đào Phấn Pastel, Giấy Ấm Sepia*).
- Tự động đồng bộ màu thanh trạng thái & thanh điều hướng hệ thống trên Android 15 (hỗ trợ đầy đủ *Edge-to-Edge*).

### ☁️ Tự động cập nhật 24/7 & Chia sẻ QR
- **Tự kiểm tra & hỏi ý kiến trước khi cập nhật (24/7 Cloud OTA):** Mỗi khi mở app trên Android hoặc PC, ứng dụng tự kiểm tra bản mới trên GitHub Releases (không cần mở PC, không cần chung Wi-Fi) và chỉ tải khi bạn xác nhận.
- **Hot-Reload thông minh:** Bản PC nạp nóng code/giao diện mới & lõi `yt-dlp` mà không cần đóng gói lại `.exe`; bản Android hỗ trợ cập nhật giao diện trong 1 giây hoặc tự tải & cài đè APK mới ngay trong app.
- **📱 Chuyển file bằng mã QR:** Quét QR trên PC để mở toàn bộ kho file hoặc tải riêng từng video/nhạc/Karaoke sang điện thoại qua mạng cục bộ hoặc đường hầm HTTPS bảo mật.

---

## 📊 So sánh tính năng PC & Android

| Tính năng | Windows (`.exe`) | Android (`.apk`) |
| :--- | :---: | :---: |
| Tải video MP4 & nhạc MP3 (320 kbps) từ 8 nền tảng | ✅ | ✅ |
| Quét YouTube Playlist & Mốc thời gian (Chapters / Bình luận) | ✅ | ✅ |
| Tải hàng loạt nhiều link (`Batch Download`) | ✅ | ✅ |
| Tải phụ đề `.srt` / `.vtt` & Lưu Thumbnail HD | ✅ | ✅ |
| Cắt video / tách MP3 / xuất ảnh động GIF (≤ 30s) | ✅ | ✅ |
| Trình phát nhạc MP3 ngoại tuyến liên tục (Shuffle / Repeat) | ✅ | ✅ |
| Bảo vệ chống tải trùng tự động (Lịch sử thông minh) | ✅ | ✅ |
| 30 bộ giao diện màu sắc (Dark & Light) | ✅ | ✅ |
| Tự kiểm tra & cập nhật 24/7 từ Cloud + cập nhật `yt-dlp` | ✅ | ✅ |
| Studio AI Karaoke, Tách giọng thành Beat & Nạp `.srt` có sẵn | ✅ | — *(gửi file sang ĐT qua QR)* |
| Cookies trình duyệt / `cookies.txt` (tải video cần đăng nhập) | ✅ | — |
| Chuyển file nhanh PC → Điện thoại bằng mã QR | ✅ | — |
| Nhận link trực tiếp từ menu **Chia sẻ (Share)** của YouTube/TikTok/FB | — | ✅ |

---

## 📁 Cấu trúc thư mục lưu file tự động

- **Trên Windows:**
  ```text
  downloads/
  ├── video/        # Video MP4 & Video Karaoke (tạo thư mục con nếu tải Playlist)
  ├── mp3/          # Nhạc MP3 320 kbps kèm ảnh bìa nhúng sẵn
  ├── gif/          # Ảnh động GIF tải về hoặc cắt từ video
  ├── subtitles/    # Phụ đề .srt / .vtt tải về hoặc AI tự tạo
  └── thumbnails/   # Ảnh bìa chất lượng cao (.jpg)
  ```
- **Trên Android:** Tự động xuất ra bộ nhớ chung `Download/SocialMediaStudio/` (chia sẵn `Video/`, `MP3/`, `GIF/`, `Subtitles/`, `Thumbnails/`) để xem ngay trong Thư viện ảnh / Trình phát nhạc của máy.

---

## 🚀 Hướng dẫn cài đặt & sử dụng

### 📱 Trên Android
1. Tải file cài đặt trực tiếp: **[SocialMediaStudio.apk](https://github.com/tatkhang15/social-media-studio/releases/download/latest/SocialMediaStudio.apk)** *(Android 7.0 trở lên)*.
2. Mở file APK vừa tải và bấm **Cài đặt** *(cấp quyền cài từ nguồn không xác định nếu Android hỏi)*.
3. Từ các phiên bản sau, ứng dụng sẽ **tự thông báo mỗi khi có bản mới** ngay trong app để bạn bấm cập nhật 1 chạm mà không cần tải thủ công nữa.

### 💻 Trên Windows (Portable `.exe`)
1. Tải trực tiếp: **[SocialMediaStudio.exe](https://github.com/tatkhang15/social-media-studio/releases/download/latest/SocialMediaStudio.exe)** và mở chạy ngay (không cần cài Python hay môi trường phát triển).
2. Nếu chạy lần đầu trên máy mới chưa có FFmpeg, app sẽ **tự động tải FFmpeg portable** vào thư mục `bin/`.
3. Đóng gói lại file `.exe` từ mã nguồn (nếu cần): chạy `build_exe.bat`.

---

## 🛠 Công nghệ sử dụng

- **Windows Desktop:** Python 3.14, FastAPI, Uvicorn, `pywebview` (Edge WebView2), `yt-dlp`, FFmpeg (`libass` / `libx264` / `libmp3lame`), `whisper.cpp`, `segno` (SVG QR), `cloudflared`.
- **Android App:** Kotlin, Android WebView (Edge-to-Edge Insets), NanoHTTPD, `youtubedl-android` (`yt-dlp` + `FFmpeg` + `aria2c`), OkHttp3, MediaStore Downloads API.

---

> **Lưu ý:** Vui lòng tôn trọng bản quyền tác giả và chỉ tải xuống, chỉnh sửa những nội dung bạn sở hữu hoặc được phép sử dụng cho mục đích cá nhân.
