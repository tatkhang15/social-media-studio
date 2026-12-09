package com.socialmediastudio.app

import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.media.MediaScannerConnection
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import android.provider.Settings
import android.text.Html
import androidx.core.content.FileProvider
import com.yausername.youtubedl_android.YoutubeDL
import com.yausername.youtubedl_android.YoutubeDLRequest
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.security.MessageDigest
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.concurrent.thread

class DownloadEngine(private val context: Context) {

    val downloadsRoot = File(context.filesDir, "downloads")
    val videoDir = File(downloadsRoot, "video")
    val mp3Dir = File(downloadsRoot, "mp3")
    val gifDir = File(downloadsRoot, "gif")
    val subDir = File(downloadsRoot, "subtitles")
    val thumbDir = File(downloadsRoot, "thumbnails")
    val partialRoot = File(downloadsRoot, "_partial")
    val dataDir = File(context.filesDir, "data")
    val otaDir = File(context.filesDir, "ota")
    private val jobsFile = File(dataDir, "jobs.json")
    private val settingsFile = File(dataDir, "settings.json")
    private val historyFile = File(dataDir, "history.json")

    private val jobsLock = Any()
    private val persistLock = Any()
    private val historyLock = Any()
    private val otaLock = Any()
    private val jobs = LinkedHashMap<String, JSONObject>()
    private val pausedIds = ConcurrentHashMap.newKeySet<String>()
    private val deletedIds = ConcurrentHashMap.newKeySet<String>()
    private val lastPersistAt = ConcurrentHashMap<String, Long>()
    private val activeProcs = ConcurrentHashMap<String, Process>()

    @Volatile
    var autoResumeOnStart: Boolean = true
        private set

    @Volatile
    var pcOtaUrl: String = ""
        private set

    @Volatile
    var pcChannelUrl: String = ""
        private set

    @Volatile
    var pcLanUrl: String = ""
        private set

    @Volatile
    private var latestCloudApkUrl: String = ""

    @Volatile
    private var latestCloudUiUrl: String = ""

    @Volatile
    private var appliedApkSha256: String = ""

    @Volatile
    private var cachedInstalledApkSha256: String? = null

    private val otaState = JSONObject().apply {
        put("status", "idle") // idle | downloading | ready | need_permission | error
        put("progress", 0.0)
        put("message", "")
        put("error", JSONObject.NULL)
    }

    private val httpClient = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(25, TimeUnit.SECONDS)
        .followRedirects(true)
        .build()

    private val fastLanClient = OkHttpClient.Builder()
        .connectTimeout(3, TimeUnit.SECONDS)
        .readTimeout(4, TimeUnit.SECONDS)
        .followRedirects(true)
        .build()

    private val noRedirectClient = OkHttpClient.Builder()
        .connectTimeout(6, TimeUnit.SECONDS)
        .readTimeout(6, TimeUnit.SECONDS)
        .followRedirects(false)
        .build()

    private val dateFmt = SimpleDateFormat("dd/MM/yyyy HH:mm", Locale.getDefault())

    init {
        listOf(downloadsRoot, videoDir, mp3Dir, gifDir, subDir, thumbDir, partialRoot, dataDir, otaDir).forEach { it.mkdirs() }
        loadSettings()
        loadPersistedJobs()
        cleanupOrphanedPartials()
    }

    fun categoryDir(category: String): File? = when (category) {
        "video" -> videoDir
        "mp3" -> mp3Dir
        "gif" -> gifDir
        "subtitles" -> subDir
        "thumbnails" -> thumbDir
        else -> null
    }

    fun onNativeLibrariesReady() {
        val toResume = mutableListOf<String>()
        synchronized(jobsLock) {
            if (autoResumeOnStart) {
                for ((id, j) in jobs) {
                    if (j.optString("status") == "interrupted") {
                        j.put("status", "queued")
                        j.put("message", "Đang tự động tải tiếp...")
                        toResume.add(id)
                    }
                }
                if (toResume.isNotEmpty()) persistJobsLocked()
            }
        }
        toResume.forEach { spawnWorker(it) }
    }

    private fun requireReady() {
        val app = StudioApp.instance
        if (!app.libsReady.get()) {
            val err = app.libsError.get()
            if (err != null) {
                throw IllegalStateException("Lỗi khởi tạo thư viện lõi: $err")
            }
            throw IllegalStateException("Ứng dụng đang khởi tạo yt-dlp & FFmpeg lần đầu, vui lòng đợi 2-3 giây...")
        }
    }

    fun getHealth(): JSONObject {
        val app = StudioApp.instance
        val ytdlpVer = if (app.libsReady.get()) {
            try {
                YoutubeDL.getInstance().version(context) ?: "ready"
            } catch (_: Exception) {
                "ready"
            }
        } else {
            "init..."
        }
        return JSONObject().apply {
            put("status", "ok")
            put("libs_ready", app.libsReady.get())
            put("libs_status", app.libsStatus.get())
            put("libs_error", app.libsError.get() ?: JSONObject.NULL)
            put("ffmpeg_available", app.libsReady.get())
            put("ytdlp_version", ytdlpVer)
            put("auto_resume_on_start", autoResumeOnStart)
            put("pc_ota_url", pcChannelUrl.ifBlank { pcOtaUrl })
            put("public_folder", "Download/SocialMediaStudio")
            put("platforms", JSONArray(listOf("youtube", "facebook", "twitter", "instagram", "tiktok", "threads", "reddit", "gif")))
        }
    }

    fun updateSettings(autoResume: Boolean): JSONObject {
        autoResumeOnStart = autoResume
        saveSettings()
        return JSONObject().put("auto_resume_on_start", autoResumeOnStart)
    }

    fun updateYtDlp(): JSONObject {
        requireReady()
        val status = YoutubeDL.getInstance().updateYoutubeDL(context, YoutubeDL.UpdateChannel.STABLE)
        val ver = YoutubeDL.getInstance().version(context) ?: ""
        return JSONObject().apply {
            put("status", status?.name ?: "DONE")
            put("version", ver)
        }
    }

    fun savePcPairing(otaUrl: String?, channelUrl: String?, lanUrl: String?): JSONObject {
        if (!otaUrl.isNullOrBlank()) pcOtaUrl = otaUrl.trim().trimEnd('/')
        if (!channelUrl.isNullOrBlank()) pcChannelUrl = channelUrl.trim().trimEnd('/')
        if (!lanUrl.isNullOrBlank()) pcLanUrl = lanUrl.trim().trimEnd('/')
        saveSettings()
        return JSONObject().apply {
            put("pc_ota_url", pcChannelUrl.ifBlank { pcOtaUrl })
            put("pc_channel_url", pcChannelUrl)
        }
    }

    fun setPcOtaUrl(rawUrl: String): JSONObject {
        val cleaned = rawUrl.trim().trimEnd('/')
        if (cleaned.isEmpty()) {
            pcOtaUrl = ""
            pcChannelUrl = ""
            pcLanUrl = ""
            saveSettings()
            return JSONObject().put("pc_ota_url", "")
        }
        if (!cleaned.startsWith("http://") && !cleaned.startsWith("https://")) {
            throw IllegalArgumentException("Đường dẫn máy tính phải bắt đầu bằng http:// hoặc https://")
        }
        if (cleaned.contains("ntfy.sh/", ignoreCase = true)) {
            pcChannelUrl = cleaned
            pcOtaUrl = ""
        } else {
            pcOtaUrl = cleaned
        }
        saveSettings()
        return JSONObject().put("pc_ota_url", pcChannelUrl.ifBlank { pcOtaUrl })
    }

    private fun tryFetchManifest(baseUrl: String, timeoutSec: Long): JSONObject? {
        val clean = baseUrl.trim().trimEnd('/')
        if (clean.isEmpty()) return null
        return try {
            val client = OkHttpClient.Builder()
                .connectTimeout(timeoutSec, TimeUnit.SECONDS)
                .readTimeout(timeoutSec + 2, TimeUnit.SECONDS)
                .followRedirects(true)
                .build()
            val req = Request.Builder().url("$clean/manifest.json").header("User-Agent", UA).build()
            client.newCall(req).execute().use { resp ->
                if (resp.isSuccessful) {
                    val txt = resp.body?.string() ?: ""
                    if (txt.startsWith("{")) JSONObject(txt) else null
                } else null
            }
        } catch (_: Exception) {
            null
        }
    }

    private fun rediscoverFromChannel(): Pair<String, String>? {
        val ch = pcChannelUrl.trim().trimEnd('/')
        if (ch.isEmpty()) return null
        return try {
            val client = OkHttpClient.Builder()
                .connectTimeout(6, TimeUnit.SECONDS)
                .readTimeout(8, TimeUnit.SECONDS)
                .followRedirects(true)
                .build()
            val req = Request.Builder().url("$ch/json?poll=1&since=all").header("User-Agent", UA).build()
            client.newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) return null
                val body = resp.body?.string() ?: return null
                var foundOta = ""
                var foundLan = ""
                for (line in body.lines().reversed()) {
                    val t = line.trim()
                    if (!t.startsWith("{")) continue
                    val env = try { JSONObject(t) } catch (_: Exception) { continue }
                    if (env.optString("event") != "message") continue
                    val msgRaw = env.optString("message").trim()
                    if (!msgRaw.startsWith("{")) continue
                    val inner = try { JSONObject(msgRaw) } catch (_: Exception) { continue }
                    val ota = inner.optClean("ota_url") ?: ""
                    val lan = inner.optClean("lan_url") ?: ""
                    if (ota.isNotBlank() || lan.isNotBlank()) {
                        foundOta = ota
                        foundLan = lan
                        break
                    }
                }
                if (foundOta.isNotBlank() || foundLan.isNotBlank()) {
                    if (foundOta.isNotBlank()) pcOtaUrl = foundOta.trimEnd('/')
                    if (foundLan.isNotBlank()) pcLanUrl = foundLan.trimEnd('/')
                    saveSettings()
                    foundOta to foundLan
                } else null
            }
        } catch (_: Exception) {
            null
        }
    }

    private fun resolveActivePcOta(): Pair<String, JSONObject>? {
        // 1. Try cached HTTPS tunnel URL first (works over 4G/5G/any Wi-Fi!)
        if (pcOtaUrl.isNotBlank()) {
            tryFetchManifest(pcOtaUrl, 4)?.let { return pcOtaUrl to it }
        }
        // 2. If PC restarted and got a fresh tunnel URL, auto-rediscover via permanent ntfy.sh channel!
        if (pcChannelUrl.isNotBlank()) {
            val discovered = rediscoverFromChannel()
            if (discovered != null) {
                val (freshOta, freshLan) = discovered
                if (freshOta.isNotBlank()) {
                    tryFetchManifest(freshOta, 6)?.let { return freshOta to it }
                }
                if (freshLan.isNotBlank()) {
                    tryFetchManifest(freshLan, 2)?.let { return freshLan to it }
                }
            }
        }
        // 3. Fallback to LAN IP if available on same Wi-Fi
        if (pcLanUrl.isNotBlank() && pcLanUrl != pcOtaUrl) {
            tryFetchManifest(pcLanUrl, 2)?.let { return pcLanUrl to it }
        }
        return null
    }

    fun getOtaStatus(): JSONObject = synchronized(otaLock) { JSONObject(otaState.toString()) }

    private fun updateOtaState(block: JSONObject.() -> Unit) {
        synchronized(otaLock) { otaState.block() }
    }

    private fun sha256OfStream(inp: java.io.InputStream): String {
        val md = MessageDigest.getInstance("SHA-256")
        val buf = ByteArray(131072)
        inp.use { stream ->
            while (true) {
                val r = stream.read(buf)
                if (r <= 0) break
                md.update(buf, 0, r)
            }
        }
        return md.digest().joinToString("") { "%02x".format(it) }
    }

    private fun getCurrentInstalledApkSha256(): String {
        cachedInstalledApkSha256?.let { return it }
        return try {
            val src = File(context.applicationInfo.sourceDir)
            if (src.exists()) {
                val h = sha256OfStream(src.inputStream())
                cachedInstalledApkSha256 = h
                h
            } else ""
        } catch (_: Exception) {
            ""
        }
    }

    private fun getCurrentUiSha256(): String {
        return try {
            val otaHtml = File(otaDir, "index.html")
            if (otaHtml.exists() && otaHtml.length() > 500) {
                sha256OfStream(otaHtml.inputStream())
            } else {
                sha256OfStream(context.assets.open("index.html"))
            }
        } catch (_: Exception) {
            ""
        }
    }

    private fun parseVersionNums(v: String): List<Int> =
        Regex("""\d+""").findAll(v).mapNotNull { it.value.toIntOrNull() }.toList().ifEmpty { listOf(0) }

    private fun isNewerVersion(latest: String, current: String): Boolean {
        val a = parseVersionNums(latest)
        val b = parseVersionNums(current)
        val n = maxOf(a.size, b.size)
        for (i in 0 until n) {
            val va = a.getOrElse(i) { 0 }
            val vb = b.getOrElse(i) { 0 }
            if (va != vb) return va > vb
        }
        return false
    }

    private fun fetchLatestYtDlpTag(): String? {
        return try {
            val req = Request.Builder()
                .url("https://github.com/yt-dlp/yt-dlp/releases/latest")
                .head()
                .header("User-Agent", UA)
                .build()
            noRedirectClient.newCall(req).execute().use { resp ->
                val loc = resp.header("Location") ?: ""
                Regex("""/tag/([^/?#]+)""").find(loc)?.groupValues?.getOrNull(1)?.trim()
            }
        } catch (_: Exception) {
            null
        }
    }

    private fun fetchCloudManifest(): JSONObject? {
        return try {
            val client = OkHttpClient.Builder()
                .connectTimeout(8, TimeUnit.SECONDS)
                .readTimeout(10, TimeUnit.SECONDS)
                .followRedirects(true)
                .build()
            val req = Request.Builder().url(CLOUD_MANIFEST_URL).header("User-Agent", UA).build()
            client.newCall(req).execute().use { resp ->
                if (resp.isSuccessful) {
                    val txt = resp.body?.string() ?: ""
                    if (txt.startsWith("{")) JSONObject(txt) else null
                } else null
            }
        } catch (_: Exception) {
            null
        }
    }

    fun checkForUpdates(): JSONObject {
        val currentYtDlp = try {
            if (StudioApp.instance.libsReady.get()) YoutubeDL.getInstance().version(context) ?: "" else ""
        } catch (_: Exception) { "" }

        val latestYtDlp = fetchLatestYtDlpTag()
        val ytdlpUpdate = !latestYtDlp.isNullOrBlank() && currentYtDlp.isNotBlank() && isNewerVersion(latestYtDlp, currentYtDlp)

        var cloudReachable = false
        var pcApkUpdate = false
        var pcApkSize = ""
        var pcUiUpdate = false
        var latestVersion = ""
        var releaseNotes = ""

        // 1. Primary 24/7 Cloud Update Channel (GitHub Releases — works anywhere, PC does NOT need to be on!)
        val cloudManifest = fetchCloudManifest()
        if (cloudManifest != null) {
            cloudReachable = true
            latestVersion = cloudManifest.optClean("version") ?: ""
            releaseNotes = cloudManifest.optClean("notes") ?: ""
            val andMeta = cloudManifest.optJSONObject("android")
            if (andMeta != null) {
                val remoteApkHash = andMeta.optClean("apk_sha256") ?: ""
                val remoteApkUrl = andMeta.optClean("apk_url") ?: ""
                if (andMeta.optBoolean("apk_available", false) && remoteApkHash.isNotBlank() && remoteApkUrl.isNotBlank()) {
                    latestCloudApkUrl = remoteApkUrl
                    val localHash = getCurrentInstalledApkSha256()
                    if (localHash.isNotBlank() && remoteApkHash != localHash) {
                        pcApkUpdate = true
                        pcApkSize = andMeta.optClean("apk_size_label") ?: ""
                    }
                }
                val remoteUiHash = andMeta.optClean("ui_sha256") ?: ""
                val remoteUiUrl = andMeta.optClean("ui_url") ?: ""
                if (andMeta.optBoolean("ui_available", false) && remoteUiHash.isNotBlank() && remoteUiUrl.isNotBlank()) {
                    latestCloudUiUrl = remoteUiUrl
                    val localUiHash = getCurrentUiSha256()
                    if (remoteUiHash != localUiHash) {
                        pcUiUpdate = true
                    }
                }
            }
        }

        // 2. Optional fallback to paired PC OTA only if Cloud was unreachable
        val isPaired = pcChannelUrl.isNotBlank() || pcOtaUrl.isNotBlank() || pcLanUrl.isNotBlank()
        var pcReachable = cloudReachable
        if (!cloudReachable && isPaired) {
            val resolved = resolveActivePcOta()
            if (resolved != null) {
                val (_, m) = resolved
                pcReachable = true
                val remoteApkHash = m.optString("apk_sha256")
                if (m.optBoolean("apk_available", false) && remoteApkHash.isNotBlank()) {
                    val localHash = getCurrentInstalledApkSha256()
                    if (localHash.isNotBlank() && remoteApkHash != localHash) {
                        pcApkUpdate = true
                        pcApkSize = m.optString("apk_size_label", "")
                    }
                }
                val remoteUiHash = m.optString("ui_sha256")
                if (m.optBoolean("ui_available", false) && remoteUiHash.isNotBlank()) {
                    val localUiHash = getCurrentUiSha256()
                    if (remoteUiHash != localUiHash) {
                        pcUiUpdate = true
                    }
                }
            }
        }

        return JSONObject().apply {
            put("ytdlp_current", currentYtDlp)
            put("ytdlp_latest", latestYtDlp ?: JSONObject.NULL)
            put("ytdlp_update", ytdlpUpdate)
            put("cloud_reachable", cloudReachable)
            put("latest_version", latestVersion)
            put("release_notes", releaseNotes)
            put("pc_paired", true)
            put("pc_ota_url", pcChannelUrl.ifBlank { pcOtaUrl })
            put("pc_reachable", pcReachable)
            put("pc_apk_update", pcApkUpdate)
            put("pc_apk_size", pcApkSize)
            put("pc_ui_update", pcUiUpdate)
        }
    }

    fun applyPcUiUpdate(): JSONObject {
        var uiUrl = latestCloudUiUrl
        if (uiUrl.isBlank()) {
            val cm = fetchCloudManifest()?.optJSONObject("android")
            uiUrl = cm?.optClean("ui_url") ?: ""
        }
        if (uiUrl.isBlank()) {
            val resolved = resolveActivePcOta()
                ?: throw IllegalStateException("Không kết nối được máy chủ cập nhật Cloud (kiểm tra kết nối mạng).")
            uiUrl = "${resolved.first.trimEnd('/')}/index.html"
        }
        val req = Request.Builder().url(uiUrl).header("User-Agent", UA).build()
        val htmlText = httpClient.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) throw RuntimeException("Không tải được giao diện mới (HTTP ${resp.code}).")
            resp.body?.string() ?: throw RuntimeException("Nội dung giao diện trống.")
        }
        if (!htmlText.contains("<!DOCTYPE html>", ignoreCase = true) || !htmlText.contains("Social Media Studio")) {
            throw RuntimeException("Gói giao diện tải về không hợp lệ.")
        }
        writeTextAtomic(File(otaDir, "index.html"), htmlText)
        return JSONObject().put("status", "updated")
    }

    fun startPcApkUpdate(): JSONObject {
        synchronized(otaLock) {
            if (otaState.optString("status") == "downloading") {
                return JSONObject(otaState.toString())
            }
            otaState.put("status", "downloading")
            otaState.put("progress", 0.0)
            otaState.put("message", "Đang kết nối máy chủ Cloud 24/7...")
            otaState.put("error", JSONObject.NULL)
        }

        thread(name = "ota-apk", isDaemon = true) {
            val tmpApk = File(otaDir, "SocialMediaStudio.apk.tmp")
            val finalApk = File(otaDir, "SocialMediaStudio.apk")
            try {
                var apkUrl = latestCloudApkUrl
                if (apkUrl.isBlank()) {
                    val cm = fetchCloudManifest()?.optJSONObject("android")
                    apkUrl = cm?.optClean("apk_url") ?: ""
                }
                if (apkUrl.isBlank()) {
                    val resolved = resolveActivePcOta()
                        ?: throw RuntimeException("Không kết nối được máy chủ cập nhật (kiểm tra lại Internet).")
                    apkUrl = "${resolved.first.trimEnd('/')}/SocialMediaStudio.apk"
                }
                val dlClient = OkHttpClient.Builder()
                    .connectTimeout(15, TimeUnit.SECONDS)
                    .readTimeout(90, TimeUnit.SECONDS)
                    .followRedirects(true)
                    .build()
                val req = Request.Builder().url(apkUrl).header("User-Agent", UA).build()
                dlClient.newCall(req).execute().use { resp ->
                    if (!resp.isSuccessful) throw RuntimeException("Không tải được file APK (HTTP ${resp.code}).")
                    val body = resp.body ?: throw RuntimeException("Dữ liệu APK trống.")
                    val total = body.contentLength()
                    var downloaded = 0L
                    var lastUi = 0L
                    tmpApk.outputStream().use { out ->
                        body.byteStream().use { inp ->
                            val buf = ByteArray(131072)
                            while (true) {
                                val r = inp.read(buf)
                                if (r == -1) break
                                out.write(buf, 0, r)
                                downloaded += r
                                val now = System.currentTimeMillis()
                                if (now - lastUi >= 200L) {
                                    lastUi = now
                                    val pct = if (total > 0) (downloaded * 100.0 / total).coerceIn(0.0, 99.0) else 0.0
                                    updateOtaState {
                                        put("status", "downloading")
                                        put("progress", Math.round(pct * 10.0) / 10.0)
                                        put("message", "☁️ Đang tải bản cập nhật (${formatBytes(downloaded)} / ${formatBytes(total)})...")
                                    }
                                }
                            }
                        }
                    }
                }
                if (tmpApk.length() < 1024 * 1024) throw RuntimeException("File APK tải về bị thiếu dung lượng.")
                if (finalApk.exists()) finalApk.delete()
                if (!tmpApk.renameTo(finalApk)) {
                    tmpApk.copyTo(finalApk, overwrite = true)
                    tmpApk.delete()
                }
                // Clear cached hot-UI so the newly installed APK uses its own bundled index.html
                File(otaDir, "index.html").delete()
                triggerApkInstall()
            } catch (e: Exception) {
                tmpApk.delete()
                updateOtaState {
                    put("status", "error")
                    put("progress", 0.0)
                    put("message", "Tải bản cập nhật thất bại.")
                    put("error", e.message ?: "Lỗi kết nối")
                }
            }
        }
        return getOtaStatus()
    }

    fun triggerApkInstall(): JSONObject {
        val apkFile = File(otaDir, "SocialMediaStudio.apk")
        if (!apkFile.exists()) throw NoSuchElementException("Chưa có file APK đã tải.")

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && !context.packageManager.canRequestPackageInstalls()) {
            val permIntent = Intent(
                Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                Uri.parse("package:${context.packageName}")
            ).apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            context.startActivity(permIntent)
            updateOtaState {
                put("status", "need_permission")
                put("progress", 100.0)
                put("message", "Hãy bật 'Cho phép từ nguồn này' trong mục vừa mở, rồi quay lại bấm '📦 Mở trình cài đặt'!")
                put("error", JSONObject.NULL)
            }
            return getOtaStatus()
        }

        val apkUri = FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", apkFile)
        val installIntent = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(apkUri, "application/vnd.android.package-archive")
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        context.startActivity(installIntent)
        updateOtaState {
            put("status", "ready")
            put("progress", 100.0)
            put("message", "Đã mở trình cài đặt Android — bấm 'Cập nhật' để hoàn tất!")
            put("error", JSONObject.NULL)
        }
        return getOtaStatus()
    }

    private fun JSONObject.optClean(key: String): String? {
        if (!has(key) || isNull(key)) return null
        val v = optString(key, "").trim()
        return if (v.isEmpty() || v.equals("null", ignoreCase = true)) null else v
    }

    private fun resolveRedditShareUrl(url: String): String {
        val uri = Uri.parse(url)
        val host = (uri.host ?: "").lowercase(Locale.ROOT)
        val path = uri.path ?: ""
        if (host == "redd.it" || host == "v.redd.it" || path.contains("/s/")) {
            try {
                val req = Request.Builder().url(url).header("User-Agent", UA).build()
                httpClient.newCall(req).execute().use { resp ->
                    val finalUrl = resp.request.url.toString()
                    val lower = finalUrl.lowercase(Locale.ROOT)
                    if (finalUrl.contains("reddit.com") && !lower.contains("/login") && !lower.contains("/over18")) {
                        return finalUrl
                    }
                }
            } catch (_: Exception) {
            }
        }
        return url
    }

    private fun resolveFacebookShareUrl(url: String): String {
        val uri = Uri.parse(url)
        val host = (uri.host ?: "").lowercase(Locale.ROOT)
        val path = uri.path ?: ""
        if (host in setOf("fb.watch", "www.fb.watch", "fb.com", "www.fb.com", "fb.gg") || path.contains("/share/")) {
            try {
                val req = Request.Builder().url(url).header("User-Agent", UA).build()
                httpClient.newCall(req).execute().use { resp ->
                    val finalUrl = resp.request.url.toString()
                    val lower = finalUrl.lowercase(Locale.ROOT)
                    if (resp.isSuccessful && finalUrl.contains("facebook.com") &&
                        !lower.contains("/login") && !lower.contains("/checkpoint") && !lower.contains("/recover")
                    ) {
                        return finalUrl
                    }
                }
            } catch (_: Exception) {
            }
        }
        return url
    }

    private fun resolveInstagramShareUrl(url: String): String {
        val uri = Uri.parse(url)
        val path = uri.path ?: ""
        if (path.contains("/share/")) {
            try {
                val req = Request.Builder().url(url).header("User-Agent", UA).build()
                httpClient.newCall(req).execute().use { resp ->
                    val finalUrl = resp.request.url.toString()
                    val lower = finalUrl.lowercase(Locale.ROOT)
                    if (resp.isSuccessful && finalUrl.contains("instagram.com") && !lower.contains("/accounts/login")) {
                        return finalUrl
                    }
                }
            } catch (_: Exception) {
            }
        }
        return url
    }

    private fun resolveGifPost(url: String): JSONObject {
        val uri = Uri.parse(url)
        val pathLower = (uri.path ?: "").lowercase(Locale.ROOT)
        val slug = (uri.path ?: "").trimEnd('/').substringAfterLast('/').ifBlank { "gif_animation" }

        if (pathLower.endsWith(".gif")) {
            return JSONObject().apply {
                put("id", UUID.randomUUID().toString().take(8))
                put("title", sanitizeFilename(slug.substringBeforeLast('.'), 75))
                put("uploader", uri.host ?: "GIF")
                put("gif_url", url)
                put("thumbnail", url)
            }
        }

        val req = Request.Builder().url(url).header("User-Agent", UA).build()
        var page = ""
        var finalUrl = url
        httpClient.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) throw RuntimeException("Không tải được trang GIF (HTTP ${resp.code}).")
            finalUrl = resp.request.url.toString()
            page = resp.body?.string() ?: ""
        }

        val title = extractMeta(page, "og:title") ?: extractMeta(page, "twitter:title") ?: sanitizeFilename(slug, 75)
        val ogImg = extractMeta(page, "og:image")
        var gifUrl = if (ogImg != null && ogImg.lowercase(Locale.ROOT).contains(".gif")) ogImg else ""

        if (gifUrl.isBlank()) {
            val patterns = listOf(
                Regex(""""(https?://media\d?\.tenor\.com/[^"]+\.gif[^"]*)""""),
                Regex(""""(https?://c\.tenor\.com/[^"]+\.gif[^"]*)""""),
                Regex(""""(https?://media\d?\.giphy\.com/media/[^"]+/giphy\.gif[^"]*)""""),
                Regex(""""(https?://i\.giphy\.com/[^"]+\.gif[^"]*)""""),
                Regex("""(https?://media\d?\.tenor\.com/[^\s"'<>]+\.gif)"""),
                Regex("""(https?://media\d?\.giphy\.com/media/[^\s"'<>]+\.gif)""")
            )
            for (pat in patterns) {
                val m = pat.find(page)
                if (m != null) {
                    gifUrl = unescapeJsonUrl(m.groupValues[1])
                    break
                }
            }
        }
        if (gifUrl.isBlank() && finalUrl.contains("giphy.com")) {
            val m = Regex("""-([A-Za-z0-9]+)(?:/|\?|$)""").find(Uri.parse(finalUrl).path ?: "")
            if (m != null) gifUrl = "https://media.giphy.com/media/${m.groupValues[1]}/giphy.gif"
        }
        if (gifUrl.isBlank()) throw RuntimeException("Không tìm thấy file .gif công khai trong đường dẫn này.")

        return JSONObject().apply {
            put("id", UUID.randomUUID().toString().take(8))
            put("title", title)
            put("uploader", if (finalUrl.lowercase(Locale.ROOT).contains("tenor")) "Tenor" else "GIPHY")
            put("gif_url", gifUrl)
            put("thumbnail", ogImg ?: gifUrl)
        }
    }

    fun validateUrl(rawUrl: String): Pair<String, String> {
        val url = rawUrl.trim()
        val uri = try {
            Uri.parse(url)
        } catch (_: Exception) {
            throw IllegalArgumentException("Đường dẫn không hợp lệ.")
        }
        val scheme = (uri.scheme ?: "").lowercase(Locale.ROOT)
        if (scheme != "http" && scheme != "https") {
            throw IllegalArgumentException("URL phải bắt đầu bằng http:// hoặc https://")
        }
        val host = (uri.host ?: "").lowercase(Locale.ROOT)
        if ((uri.path ?: "").lowercase(Locale.ROOT).endsWith(".gif")) {
            return url to "gif"
        }
        for ((plat, hosts) in PLATFORM_HOSTS) {
            val matched = hosts.any { h -> host == h || host.endsWith(".$h") }
            if (matched) {
                val resolved = when (plat) {
                    "reddit" -> resolveRedditShareUrl(url)
                    "facebook" -> resolveFacebookShareUrl(url)
                    "instagram" -> resolveInstagramShareUrl(url)
                    else -> url
                }
                return resolved to plat
            }
        }
        throw IllegalArgumentException("Chỉ hỗ trợ YouTube, Facebook, X/Twitter, Instagram, TikTok, Threads, Reddit và GIF.")
    }

    private fun extractPlaylistId(url: String): Pair<String?, Boolean> {
        val uri = Uri.parse(url)
        val listId = uri.getQueryParameter("list")
        val isDirect = (uri.path ?: "").trimEnd('/').endsWith("/playlist")
        return listId to isDirect
    }

    fun getInfo(rawUrl: String): JSONObject {
        requireReady()
        val (url, platform) = validateUrl(rawUrl)

        if (platform == "youtube") {
            val (listId, isDirect) = extractPlaylistId(url)
            if (isDirect && !listId.isNullOrBlank()) {
                return getPlaylist(url)
            }
        }

        if (platform == "gif") {
            val meta = resolveGifPost(url)
            return JSONObject().apply {
                put("is_playlist", false)
                put("id", meta.optString("id"))
                put("platform", "gif")
                put("platform_label", "GIF")
                put("title", meta.optString("title"))
                put("uploader", meta.optString("uploader"))
                put("duration", 0)
                put("duration_string", "Ảnh động GIF")
                put("thumbnail", meta.optString("thumbnail"))
                put("has_video", true)
                put("resolutions", JSONArray(listOf(1080, 720, 480)))
                put("chapters", JSONArray())
                put("chapters_source", "")
            }
        }

        if (platform == "threads") {
            val meta = resolveThreadsPost(url)
            return JSONObject().apply {
                put("is_playlist", false)
                put("id", meta.optString("id"))
                put("platform", "threads")
                put("platform_label", "Threads")
                put("title", meta.optString("title"))
                put("uploader", meta.optString("uploader"))
                put("duration", 0)
                put("duration_string", "Tự động")
                put("thumbnail", meta.optString("thumbnail"))
                put("has_video", meta.optString("video_url").isNotBlank())
                put("resolutions", JSONArray(listOf(1080, 720, 480, 360)))
                put("chapters", JSONArray())
                put("chapters_source", "")
            }
        }

        val req = YoutubeDLRequest(url).apply {
            addOption("--dump-single-json")
            addOption("--no-playlist")
            addOption("--playlist-items", "1")
            addOption("--skip-download")
            addOption("--no-warnings")
        }
        val resp = YoutubeDL.getInstance().execute(req)
        val root = JSONObject(resp.out.trim())
        val info = firstEntry(root)
        val duration = info.optDouble("duration", 0.0).takeIf { !it.isNaN() } ?: 0.0
        val (chapters, chSource) = extractChapters(info, duration)
        val (listId, _) = if (platform == "youtube") extractPlaylistId(url) else (null to false)

        return JSONObject().apply {
            put("is_playlist", false)
            put("id", info.optClean("id") ?: "")
            put("platform", platform)
            put("platform_label", PLATFORM_LABELS[platform] ?: platform)
            put("title", info.optClean("title") ?: info.optClean("description") ?: "Không có tiêu đề")
            put("uploader", info.optClean("uploader") ?: info.optClean("channel") ?: "Không rõ tác giả")
            put("duration", duration.toLong())
            put("duration_string", formatDuration(duration))
            put("thumbnail", info.optClean("thumbnail") ?: "")
            if (info.has("view_count") && !info.isNull("view_count")) {
                put("view_count", info.optLong("view_count"))
            }
            put("has_video", true)
            put("resolutions", extractResolutions(info))
            put("chapters", chapters)
            put("chapters_source", chSource)
            if (!listId.isNullOrBlank()) put("playlist_id", listId)
        }
    }

    fun scanCommentChapters(rawUrl: String): JSONObject {
        requireReady()
        val (url, platform) = validateUrl(rawUrl)
        if (platform != "youtube") {
            return JSONObject().put("chapters", JSONArray()).put("chapters_source", "").put("scanned_comments", 0)
        }
        val req = YoutubeDLRequest(url).apply {
            addOption("--dump-single-json")
            addOption("--no-playlist")
            addOption("--skip-download")
            addOption("--write-comments")
            addOption("--extractor-args", "youtube:max_comments=15,15,0,0;comment_sort=top")
            addOption("--no-warnings")
        }
        val resp = YoutubeDL.getInstance().execute(req)
        val info = firstEntry(JSONObject(resp.out.trim()))
        val duration = info.optDouble("duration", 0.0).takeIf { !it.isNaN() } ?: 0.0
        val commentsArr = info.optJSONArray("comments") ?: JSONArray()
        val comments = mutableListOf<JSONObject>()
        for (i in 0 until commentsArr.length()) {
            val c = commentsArr.optJSONObject(i) ?: continue
            if (c.optString("text").isNotBlank()) comments.add(c)
        }
        comments.sortWith(
            compareByDescending<JSONObject> { if (it.optBoolean("is_pinned", false)) 1 else 0 }
                .thenByDescending { it.optLong("like_count", 0L) }
        )

        var bestChapters = JSONArray()
        var bestAuthor = ""
        for (c in comments) {
            val parsed = parseTimestampsFromText(c.optString("text"), duration)
            if (parsed.length() > bestChapters.length()) {
                bestChapters = parsed
                bestAuthor = c.optString("author")
                if (c.optBoolean("is_pinned", false) && parsed.length() >= 2) break
            }
        }
        return JSONObject().apply {
            put("chapters", bestChapters)
            put("chapters_source", if (bestChapters.length() > 0) "comment" else "")
            put("comment_author", bestAuthor)
            put("scanned_comments", comments.size)
        }
    }

    fun getPlaylist(rawUrl: String): JSONObject {
        requireReady()
        val (url, platform) = validateUrl(rawUrl)
        if (platform != "youtube") {
            throw IllegalArgumentException("Quét Playlist hiện hỗ trợ đường dẫn YouTube.")
        }
        val (listId, _) = extractPlaylistId(url)
        val targetUrl = if (!listId.isNullOrBlank()) "https://www.youtube.com/playlist?list=$listId" else url
        val req = YoutubeDLRequest(targetUrl).apply {
            addOption("--dump-single-json")
            addOption("--flat-playlist")
            addOption("--yes-playlist")
            addOption("--playlist-end", "200")
            addOption("--skip-download")
            addOption("--ignore-errors")
            addOption("--no-warnings")
        }
        val resp = YoutubeDL.getInstance().execute(req)
        val info = JSONObject(resp.out.trim())
        val rawEntries = info.optJSONArray("entries") ?: JSONArray()
        val entries = JSONArray()
        for (i in 0 until rawEntries.length()) {
            val raw = rawEntries.optJSONObject(i) ?: continue
            val vidId = raw.optString("id")
            val title = raw.optString("title").trim()
            if (vidId.isBlank() || title == "[Deleted video]" || title == "[Private video]") continue
            var vUrl = raw.optString("url")
            if (!vUrl.startsWith("http")) vUrl = "https://www.youtube.com/watch?v=$vidId"
            val dur = raw.optDouble("duration", 0.0).takeIf { !it.isNaN() } ?: 0.0
            entries.put(
                JSONObject().apply {
                    put("index", entries.length() + 1)
                    put("id", vidId)
                    put("title", title.ifBlank { "Video ${entries.length() + 1}" })
                    put("uploader", raw.optString("uploader").ifBlank { info.optString("uploader") })
                    put("duration", dur.toLong())
                    put("duration_string", if (dur > 0) formatDuration(dur) else "")
                    put("url", vUrl)
                }
            )
        }
        return JSONObject().apply {
            put("is_playlist", true)
            put("platform", "youtube")
            put("platform_label", "YouTube Playlist")
            put("id", info.optString("id", listId ?: ""))
            put("title", info.optString("title", "YouTube Playlist"))
            put("uploader", info.optString("uploader", "YouTube"))
            put("count", entries.length())
            put("entries", entries)
        }
    }

    fun downloadThumbnail(rawUrl: String): JSONObject {
        requireReady()
        val (url, platform) = validateUrl(rawUrl)
        val thumbUrl: String
        val title: String
        val vidId: String
        if (platform == "gif") {
            val meta = resolveGifPost(url)
            thumbUrl = meta.optString("thumbnail")
            title = meta.optString("title", "gif_thumb")
            vidId = meta.optString("id")
        } else if (platform == "threads") {
            val meta = resolveThreadsPost(url)
            thumbUrl = meta.optString("thumbnail")
            title = meta.optString("title", "threads_thumb")
            vidId = meta.optString("id")
        } else {
            val info = getInfo(url)
            thumbUrl = info.optString("thumbnail")
            title = info.optString("title", "${platform}_thumb")
            vidId = info.optString("id")
        }
        val saved = saveThumbnailFile(thumbUrl, title, vidId, platform)
            ?: throw RuntimeException("Không tải được ảnh Thumbnail.")
        publishToPublicDownloads(saved, "thumbnails", null)
        return JSONObject().apply {
            put("category", "thumbnails")
            put("name", saved.name)
            put("display_name", saved.name)
            put("ext", "jpg")
            put("size", formatBytes(saved.length()))
            put("folder", "Download/SocialMediaStudio/Thumbnails")
        }
    }

    fun downloadSubtitles(rawUrl: String, langCsv: String = "vi,en", titleOverride: String? = null): JSONObject {
        requireReady()
        val (url, _) = validateUrl(rawUrl)
        val cleanLangs = langCsv.split(",").map { it.trim() }.filter { it.isNotEmpty() }.joinToString(",").ifBlank { "vi,en" }
        val tmpDir = File(partialRoot, "sub_${UUID.randomUUID().toString().take(8)}").apply { mkdirs() }
        val savedNames = mutableListOf<String>()
        try {
            val tmpl = if (!titleOverride.isNullOrBlank()) {
                "${sanitizeFilename(titleOverride, 80)}.%(ext)s"
            } else {
                "%(title).80B [%(id)s].%(ext)s"
            }
            val req = YoutubeDLRequest(url).apply {
                addOption("-o", File(tmpDir, tmpl).absolutePath)
                addOption("--no-playlist")
                addOption("--playlist-items", "1")
                addOption("--skip-download")
                addOption("--write-subs")
                addOption("--write-auto-subs")
                addOption("--sub-langs", cleanLangs)
                addOption("--sub-format", "srt/vtt/best")
                addOption("--convert-subs", "srt")
                addOption("--restrict-filenames")
            }
            YoutubeDL.getInstance().execute(req, "sub_${System.currentTimeMillis()}")
            tmpDir.listFiles()
                ?.filter { it.isFile && it.extension.lowercase(Locale.ROOT) in setOf("srt", "vtt") }
                ?.forEach { f ->
                    val dest = uniqueFile(subDir, f.name)
                    f.copyTo(dest, overwrite = true)
                    f.delete()
                    publishToPublicDownloads(dest, "subtitles", null)
                    savedNames.add(dest.name)
                }
        } finally {
            tmpDir.deleteRecursively()
        }
        if (savedNames.isEmpty()) {
            throw NoSuchElementException("Video này không có phụ đề ($cleanLangs) hoặc không hỗ trợ phụ đề.")
        }
        return JSONObject().apply {
            put("count", savedNames.size)
            put("files", JSONArray(savedNames))
            put("folder", "Download/SocialMediaStudio/Subtitles")
        }
    }

    fun startBatchDownload(body: JSONObject): JSONObject {
        requireReady()
        val arr = body.optJSONArray("urls") ?: throw IllegalArgumentException("Danh sách đường dẫn trống.")
        var queued = 0
        val errors = mutableListOf<String>()
        for (i in 0 until arr.length()) {
            val raw = arr.optString(i, "").trim()
            if (raw.isBlank() || raw.equals("null", ignoreCase = true)) continue
            try {
                val single = JSONObject().apply {
                    put("url", raw)
                    put("media_type", body.optClean("media_type") ?: "mp4")
                    put("quality", body.optClean("quality") ?: "best")
                    put("save_thumbnail", body.optBoolean("save_thumbnail", false))
                    put("embed_thumbnail", body.optBoolean("embed_thumbnail", true))
                    val subLang = body.optClean("subtitle_lang")
                    if (subLang != null) put("subtitle_lang", subLang)
                }
                startDownload(single)
                queued++
            } catch (e: Exception) {
                errors.add("${raw.take(50)}: ${e.message ?: "Lỗi"}")
            }
        }
        if (queued == 0 && errors.isNotEmpty()) {
            throw IllegalArgumentException(errors.first())
        }
        return JSONObject().apply {
            put("queued_count", queued)
            put("error_count", errors.size)
            put("errors", JSONArray(errors.take(5)))
        }
    }

    fun startDownload(body: JSONObject): JSONObject {
        requireReady()
        val (url, platform) = validateUrl(body.optClean("url") ?: "")
        val mediaType = if (body.optClean("media_type") == "mp3") "mp3" else "mp4"
        val quality = body.optClean("quality") ?: if (mediaType == "mp3") "320" else "best"
        val startTime = body.optClean("start_time")
        val endTime = body.optClean("end_time")
        val customTitle = body.optClean("custom_title")
        val subfolder = body.optClean("subfolder")?.let { sanitizeFilename(it, 65) }
        val saveThumb = body.optBoolean("save_thumbnail", false)
        val embedThumb = body.optBoolean("embed_thumbnail", true)
        val subtitleLang = body.optClean("subtitle_lang")
        val force = body.optBoolean("force", false)

        if (startTime != null) parseTimestamp(startTime)
        if (endTime != null) parseTimestamp(endTime)
        if (startTime != null && endTime != null) {
            val s = parseTimestamp(startTime)
            val e = parseTimestamp(endTime)
            if (e <= s) throw IllegalArgumentException("Thời gian kết thúc phải lớn hơn thời gian bắt đầu.")
        }

        // Smart resume if an interrupted/paused job with identical parameters already exists
        var existingId: String? = null
        synchronized(jobsLock) {
            for ((jid, ex) in jobs) {
                val st = ex.optString("status")
                if (st in setOf("interrupted", "paused", "error") &&
                    ex.optClean("url") == url &&
                    ex.optClean("media_type") == mediaType &&
                    ex.optClean("quality") == quality &&
                    ex.optClean("start_time") == startTime &&
                    ex.optClean("end_time") == endTime
                ) {
                    existingId = jid
                    ex.put("status", "queued")
                    ex.put("error", JSONObject.NULL)
                    ex.put("message", "Phát hiện tiến trình cũ — đang tải tiếp từ phần đã lưu...")
                    persistJobsLocked()
                    break
                }
            }
        }
        if (existingId != null) {
            spawnWorker(existingId!!)
            val copy = synchronized(jobsLock) { JSONObject(jobs[existingId]!!.toString()) }
            copy.put("resumed_existing", true)
            return copy
        }

        if (!force && startTime == null && endTime == null) {
            val dup = findDuplicateDownload(url, mediaType)
            if (dup != null) {
                return JSONObject().apply {
                    put("duplicate", true)
                    put("existing", dup)
                    put("message", "File này đã có sẵn trong thư viện (${dup.optString("filename")}).")
                }
            }
        }

        val jobId = UUID.randomUUID().toString().replace("-", "").take(10)
        val now = System.currentTimeMillis()
        val job = JSONObject().apply {
            put("id", jobId)
            put("url", url)
            put("platform", platform)
            put("platform_label", PLATFORM_LABELS[platform] ?: platform)
            put("media_type", mediaType)
            put("quality", quality)
            put("start_time", startTime ?: JSONObject.NULL)
            put("end_time", endTime ?: JSONObject.NULL)
            put("custom_title", customTitle ?: JSONObject.NULL)
            put("subfolder", subfolder ?: JSONObject.NULL)
            put("save_thumbnail", saveThumb)
            put("embed_thumbnail", embedThumb)
            put("subtitle_lang", subtitleLang ?: JSONObject.NULL)
            put("title", customTitle ?: "Đang tải từ ${PLATFORM_LABELS[platform] ?: platform}...")
            put("status", "queued")
            put("progress", 0.0)
            put("speed", "")
            put("eta", "")
            put("partial_size", "")
            put("message", "Đã thêm vào hàng đợi...")
            put("category", if (mediaType == "mp3") "mp3" else "video")
            put("filename", JSONObject.NULL)
            put("file_size", "")
            put("error", JSONObject.NULL)
            put("created_at", now)
            put("updated_at", now)
        }
        synchronized(jobsLock) {
            jobs[jobId] = job
            persistJobsLocked()
        }
        spawnWorker(jobId)
        return JSONObject(job.toString())
    }

    fun listJobs(): JSONArray {
        val list = synchronized(jobsLock) {
            jobs.values.map { JSONObject(it.toString()) }
        }.sortedByDescending { it.optLong("created_at", 0L) }.take(50)
        return JSONArray(list)
    }

    fun pauseJob(jobId: String): JSONObject {
        pausedIds.add(jobId)
        try {
            YoutubeDL.getInstance().destroyProcessById(jobId)
        } catch (_: Exception) {
        }
        activeProcs.remove(jobId)?.destroyForcibly()
        updateJob(jobId, persist = true) {
            if (optString("status") in setOf("queued", "downloading", "processing")) {
                put("status", "paused")
                put("speed", "")
                put("eta", "")
                val pSize = formatBytes(measurePartialBytes(jobId))
                put("partial_size", pSize)
                put("message", "Đã tạm dừng (giữ $pSize dữ liệu tạm). Bấm Tiếp tục để tải tiếp.")
            }
        }
        syncForegroundService()
        return synchronized(jobsLock) { JSONObject(jobs[jobId]?.toString() ?: "{}") }
    }

    fun resumeJob(jobId: String): JSONObject {
        pausedIds.remove(jobId)
        deletedIds.remove(jobId)
        val shouldStart = synchronized(jobsLock) {
            val j = jobs[jobId] ?: throw NoSuchElementException("Không tìm thấy tác vụ.")
            if (j.optString("status") in setOf("queued", "downloading", "processing")) {
                false
            } else {
                j.put("status", "queued")
                j.put("error", JSONObject.NULL)
                j.put("message", "Đang tiếp tục tải từ phần đã lưu...")
                persistJobsLocked()
                true
            }
        }
        if (shouldStart) spawnWorker(jobId)
        return synchronized(jobsLock) { JSONObject(jobs[jobId]!!.toString()) }
    }

    fun resumeAll(): JSONObject {
        val ids = mutableListOf<String>()
        synchronized(jobsLock) {
            for ((jid, j) in jobs) {
                if (j.optString("status") in setOf("interrupted", "paused", "error")) {
                    j.put("status", "queued")
                    j.put("error", JSONObject.NULL)
                    j.put("message", "Đang tiếp tục tải từ phần đã lưu...")
                    ids.add(jid)
                }
            }
            if (ids.isNotEmpty()) persistJobsLocked()
        }
        ids.forEach {
            pausedIds.remove(it)
            deletedIds.remove(it)
            spawnWorker(it)
        }
        return JSONObject().put("resumed_count", ids.size)
    }

    fun clearDoneJobs(scope: String = "done"): JSONObject {
        val statuses = if (scope == "finished") setOf("done", "error") else setOf("done")
        val removed = mutableListOf<String>()
        synchronized(jobsLock) {
            val keys = jobs.keys.toList()
            for (k in keys) {
                if (jobs[k]?.optString("status") in statuses) {
                    jobs.remove(k)
                    removed.add(k)
                }
            }
            if (removed.isNotEmpty()) persistJobsLocked()
        }
        removed.forEach { File(partialRoot, it).deleteRecursively() }
        return JSONObject().put("cleared_count", removed.size)
    }

    fun deleteJob(jobId: String): JSONObject {
        deletedIds.add(jobId)
        pausedIds.add(jobId)
        try {
            YoutubeDL.getInstance().destroyProcessById(jobId)
        } catch (_: Exception) {
        }
        activeProcs.remove(jobId)?.destroyForcibly()
        synchronized(jobsLock) {
            jobs.remove(jobId)
            persistJobsLocked()
        }
        File(partialRoot, jobId).deleteRecursively()
        syncForegroundService()
        return JSONObject().put("deleted", jobId)
    }

    private fun spawnWorker(jobId: String) {
        pausedIds.remove(jobId)
        deletedIds.remove(jobId)
        syncForegroundService()
        thread(name = "dl-$jobId", isDaemon = true) {
            executeJob(jobId)
        }
    }

    private fun executeJob(jobId: String) {
        val job = synchronized(jobsLock) { jobs[jobId]?.let { JSONObject(it.toString()) } } ?: return
        val url = job.optClean("url") ?: return
        val platform = job.optClean("platform") ?: "youtube"
        val mediaType = job.optClean("media_type") ?: "mp4"
        val quality = job.optClean("quality") ?: if (mediaType == "mp3") "320" else "best"
        val startTime = job.optClean("start_time")
        val endTime = job.optClean("end_time")
        val customTitle = job.optClean("custom_title")
        val subfolder = job.optClean("subfolder")
        val saveThumb = job.optBoolean("save_thumbnail", false)
        val embedThumb = job.optBoolean("embed_thumbnail", true)
        val subtitleLang = job.optClean("subtitle_lang")

        val partialDir = File(partialRoot, jobId).apply { mkdirs() }
        val existingBytes = measurePartialBytes(jobId)
        updateJob(jobId, persist = true) {
            put("status", "downloading")
            put("error", JSONObject.NULL)
            put(
                "message",
                if (existingBytes > 0) "Đang tải tiếp (đã có ${formatBytes(existingBytes)})..."
                else "Đang kết nối ${PLATFORM_LABELS[platform] ?: platform}..."
            )
            if (existingBytes > 0) put("partial_size", formatBytes(existingBytes))
        }
        syncForegroundService()

        try {
            if (platform == "gif") {
                val gmeta = resolveGifPost(url)
                val gtitle = customTitle ?: gmeta.optString("title", "gif_animation")
                updateJob(jobId, persist = true) {
                    put("title", gtitle)
                    put("category", "gif")
                    put("message", "Đang tải ảnh động GIF...")
                }
                val req = Request.Builder().url(gmeta.optString("gif_url")).header("User-Agent", UA).build()
                val destGif = uniqueFile(gifDir, "${sanitizeFilename(gtitle, 85)}.gif")
                httpClient.newCall(req).execute().use { resp ->
                    if (!resp.isSuccessful) throw RuntimeException("Tải GIF thất bại (HTTP ${resp.code}).")
                    val body = resp.body ?: throw RuntimeException("Không có dữ liệu GIF.")
                    val tot = body.contentLength()
                    var dl = 0L
                    destGif.outputStream().use { out ->
                        body.byteStream().use { inp ->
                            val buf = ByteArray(32768)
                            while (true) {
                                if (pausedIds.contains(jobId) || deletedIds.contains(jobId)) {
                                    destGif.delete()
                                    return
                                }
                                val r = inp.read(buf)
                                if (r == -1) break
                                out.write(buf, 0, r)
                                dl += r
                                if (tot > 0) {
                                    updateJob(jobId, persist = false) {
                                        put("progress", Math.round((dl * 1000.0 / tot)).coerceAtMost(990L) / 10.0)
                                        put("message", "Đang tải GIF (${formatBytes(dl)} / ${formatBytes(tot)})...")
                                    }
                                }
                            }
                        }
                    }
                }
                publishToPublicDownloads(destGif, "gif", null)
                partialDir.deleteRecursively()
                val gifSize = formatBytes(destGif.length())
                recordDownloadHistory(
                    url = url,
                    platform = platform,
                    mediaType = "mp4",
                    category = "gif",
                    filename = destGif.name,
                    title = customTitle ?: destGif.nameWithoutExtension,
                    fileSize = gifSize,
                    isTrim = false
                )
                updateJob(jobId, persist = true) {
                    put("status", "done")
                    put("progress", 100.0)
                    put("category", "gif")
                    put("filename", destGif.name)
                    put("file_size", gifSize)
                    put("message", "Hoàn tất — đã lưu vào Download/SocialMediaStudio/GIF/")
                }
                return
            }

            var targetUrl = url
            var threadsTitle: String? = null
            var threadsThumb: String? = null
            var threadsId: String? = null
            if (platform == "threads") {
                try {
                    val meta = resolveThreadsPost(url)
                    val vUrl = meta.optClean("video_url")
                    if (!vUrl.isNullOrBlank()) {
                        targetUrl = vUrl
                        threadsTitle = meta.optClean("title")
                        threadsThumb = meta.optClean("thumbnail")
                        threadsId = meta.optClean("id")
                        updateJob(jobId, persist = true) {
                            put("title", customTitle ?: threadsTitle ?: "Threads Video")
                        }
                    }
                } catch (_: Exception) {
                    // Fall through to let yt-dlp's native Threads extractor attempt download
                }
            }

            val qLabel = when {
                mediaType == "mp3" -> "${quality}kbps"
                quality == "best" -> "best"
                else -> "${quality}p"
            }
            val trimTag = if (startTime != null || endTime != null) {
                val sTag = formatTsTag(parseTimestamp(startTime ?: "0"))
                val eTag = if (endTime != null) formatTsTag(parseTimestamp(endTime)) else "end"
                " [$sTag-$eTag]"
            } else ""

            val templateName = when {
                customTitle != null -> "${sanitizeFilename(customTitle, 80)} [%(id)s] ($qLabel)$trimTag.%(ext)s"
                threadsTitle != null -> "${sanitizeFilename(threadsTitle, 80)} [${sanitizeFilename(threadsId ?: jobId, 20)}] ($qLabel)$trimTag.%(ext)s"
                else -> "%(title).80B [%(id)s] ($qLabel)$trimTag.%(ext)s"
            }

            fun buildYtDlpRequest(useAria2: Boolean): YoutubeDLRequest = YoutubeDLRequest(targetUrl).apply {
                addOption("-o", File(partialDir, templateName).absolutePath)
                addOption("--no-playlist")
                addOption("--playlist-items", "1")
                addOption("--continue")
                addOption("--no-overwrites")
                addOption("--retries", "15")
                addOption("--fragment-retries", "20")
                addOption("--socket-timeout", "30")
                addOption("--restrict-filenames")
                addOption("--newline")

                if (startTime != null || endTime != null) {
                    val sSec = startTime ?: "00:00"
                    val eSec = endTime ?: "inf"
                    addOption("--download-sections", "*$sSec-$eSec")
                    if (mediaType == "mp4") {
                        addOption("--force-keyframes-at-cuts")
                    }
                } else if (useAria2) {
                    // Use aria2c 16-connection accelerator on YouTube full downloads
                    addOption("--downloader", "aria2c")
                    addOption("--downloader-args", "aria2c:-x 16 -s 16 -k 1M --continue=true --file-allocation=none")
                } else {
                    // Native yt-dlp downloader for Facebook, TikTok, Instagram, X, Reddit, Threads
                    // (avoids aria2c failures on HLS/DASH/cookie-gated social CDNs!)
                    addOption("--concurrent-fragments", "6")
                }

                if (mediaType == "mp3") {
                    val br = if (quality in setOf("320", "192", "128")) quality else "320"
                    addOption("-f", "bestaudio/best")
                    addOption("-x")
                    addOption("--audio-format", "mp3")
                    addOption("--audio-quality", "${br}K")
                    addOption("--postprocessor-args", "ExtractAudio+ffmpeg_o:-compression_level 7")
                    if (embedThumb && platform != "threads") {
                        addOption("--embed-thumbnail")
                        addOption("--add-metadata")
                    }
                } else {
                    val fmt = if (quality == "best") {
                        "bestvideo[vcodec!^=av01]+bestaudio[ext=m4a]/bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best[ext=mp4]/best"
                    } else {
                        val hInt = quality.toIntOrNull() ?: 1080
                        if (hInt <= 1080) {
                            "bestvideo[height<=$hInt][vcodec^=avc1]+bestaudio[ext=m4a]/bestvideo[height<=$hInt][vcodec!^=av01]+bestaudio[ext=m4a]/bestvideo[height<=$hInt][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=$hInt]+bestaudio/best[height<=$hInt][ext=mp4]/best[height<=$hInt]/best"
                        } else {
                            "bestvideo[height<=$hInt][vcodec!^=av01]+bestaudio[ext=m4a]/bestvideo[height<=$hInt][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=$hInt]+bestaudio/best[height<=$hInt][ext=mp4]/best[height<=$hInt]/best"
                        }
                    }
                    addOption("-f", fmt)
                    addOption("--merge-output-format", "mp4")
                }
            }

            val useAria2Primary = (platform == "youtube" && startTime == null && endTime == null)
            var lastUiMs = 0L
            val progressCb: (Float, Long, String) -> Unit = cb@{ progress, etaSec, line ->
                if (pausedIds.contains(jobId) || deletedIds.contains(jobId)) return@cb
                val nowMs = System.currentTimeMillis()
                if (nowMs - lastUiMs < 350L && progress < 99f) return@cb
                lastUiMs = nowMs

                val pct = if (progress >= 0f) progress.toDouble().coerceIn(0.0, 99.0) else -1.0
                val spd = extractSpeedFromLine(line)
                val etaStr = if (etaSec > 0) formatDuration(etaSec.toDouble()) else ""
                val isPost = line.contains("[ExtractAudio]") || line.contains("[Merger]") || line.contains("[ffmpeg]")
                updateJob(jobId, persist = false) {
                    if (isPost) {
                        put("status", "processing")
                        put("progress", 95.0)
                        put("speed", "")
                        put("message", if (mediaType == "mp3") "Đang chuyển đổi MP3 bằng FFmpeg..." else "Đang ghép video & âm thanh...")
                    } else {
                        put("status", "downloading")
                        if (pct >= 0.0) put("progress", Math.round(pct * 10.0) / 10.0)
                        if (spd.isNotBlank()) put("speed", spd)
                        if (etaStr.isNotBlank()) put("eta", etaStr)
                        val msg = buildString {
                            append(
                                when {
                                    startTime != null || endTime != null -> "✂ Đang cắt & tải..."
                                    useAria2Primary -> "⚡ Đang tải (16 luồng)..."
                                    else -> "⬇ Đang tải từ ${PLATFORM_LABELS[platform] ?: platform}..."
                                }
                            )
                            if (pct >= 0.0) append(" ${String.format(Locale.US, "%.1f", pct)}%")
                        }
                        put("message", msg)
                    }
                }
                syncForegroundService()
            }

            try {
                YoutubeDL.getInstance().execute(buildYtDlpRequest(useAria2Primary), jobId, progressCb)
            } catch (firstErr: Exception) {
                if (useAria2Primary && !pausedIds.contains(jobId) && !deletedIds.contains(jobId)) {
                    // Seamless automatic fallback to native downloader if aria2c failed on a YouTube stream
                    updateJob(jobId, persist = false) {
                        put("message", "Chuyển sang chế độ tải tương thích cao...")
                    }
                    YoutubeDL.getInstance().execute(buildYtDlpRequest(false), jobId, progressCb)
                } else {
                    throw firstErr
                }
            }

            if (pausedIds.contains(jobId) || deletedIds.contains(jobId)) return

            val wantedExts = if (mediaType == "mp3") setOf("mp3", "m4a") else setOf("mp4", "mkv", "webm")
            val produced = partialDir.listFiles()
                ?.filter { it.isFile && !it.name.endsWith(".part") && !it.name.endsWith(".aria2") && it.extension.lowercase(Locale.ROOT) in wantedExts }
                ?.maxByOrNull { it.length() }
                ?: throw RuntimeException("Không tìm thấy file đầu ra sau khi tải.")

            val targetCat = if (mediaType == "mp3") "mp3" else "video"
            var destDir = categoryDir(targetCat)!!
            if (!subfolder.isNullOrBlank()) {
                destDir = File(destDir, subfolder).apply { mkdirs() }
            }
            val destFile = uniqueFile(destDir, produced.name)
            produced.copyTo(destFile, overwrite = true)
            produced.delete()

            // Publish directly to phone's public Download/SocialMediaStudio/ folder!
            publishToPublicDownloads(destFile, targetCat, subfolder)

            if (saveThumb) {
                try {
                    val tUrl = threadsThumb ?: getInfo(url).optString("thumbnail")
                    val savedThumb = saveThumbnailFile(tUrl, customTitle ?: destFile.nameWithoutExtension, threadsId ?: jobId, platform)
                    if (savedThumb != null) publishToPublicDownloads(savedThumb, "thumbnails", null)
                } catch (_: Exception) {
                }
            }

            var subCount = 0
            if (!subtitleLang.isNullOrBlank() && platform in setOf("youtube", "facebook", "twitter", "tiktok")) {
                try {
                    subCount = downloadSubtitles(url, subtitleLang, customTitle ?: destFile.nameWithoutExtension).optInt("count", 0)
                } catch (_: Exception) {
                }
            }

            partialDir.deleteRecursively()

            val relPath = destFile.relativeTo(categoryDir(targetCat)!!).path.replace("\\", "/")
            val pubPath = buildString {
                append("Download/SocialMediaStudio/")
                append(if (targetCat == "mp3") "MP3" else "Video")
                if (!subfolder.isNullOrBlank()) append("/$subfolder")
            }
            val subNote = if (subCount > 0) " • kèm $subCount phụ đề" else ""
            val finalSizeStr = formatBytes(destFile.length())
            recordDownloadHistory(
                url = url,
                platform = platform,
                mediaType = mediaType,
                category = targetCat,
                filename = relPath,
                title = customTitle ?: destFile.nameWithoutExtension,
                fileSize = finalSizeStr,
                isTrim = (startTime != null || endTime != null)
            )

            updateJob(jobId, persist = true) {
                if (customTitle == null && optString("title").startsWith("Đang tải")) {
                    put("title", destFile.nameWithoutExtension)
                }
                put("status", "done")
                put("progress", 100.0)
                put("speed", "")
                put("eta", "00:00")
                put("category", targetCat)
                put("filename", relPath)
                put("file_size", finalSizeStr)
                put("partial_size", "")
                put("message", "Hoàn tất — đã lưu vào $pubPath/$subNote")
            }
        } catch (e: Exception) {
            if (deletedIds.contains(jobId) || pausedIds.contains(jobId)) return
            val pBytes = measurePartialBytes(jobId)
            val hasPartial = pBytes > 0
            val cleanErr = (e.message ?: "Lỗi tải xuống").replace(Regex("\u001B\\[[;\\d]*m"), "").take(300)
            updateJob(jobId, persist = true) {
                put("status", if (hasPartial) "interrupted" else "error")
                put("speed", "")
                put("eta", "")
                put("partial_size", if (hasPartial) formatBytes(pBytes) else "")
                put(
                    "message",
                    if (hasPartial) "Bị ngắt mạng (đã giữ ${formatBytes(pBytes)}). Bấm Tiếp tục để tải tiếp!"
                    else "Tải thất bại"
                )
                put("error", cleanErr)
            }
        } finally {
            syncForegroundService()
        }
    }

    fun trimMedia(body: JSONObject): JSONObject {
        requireReady()
        val category = body.optClean("category") ?: ""
        val filename = body.optClean("filename") ?: ""
        val startStr = body.optClean("start_time") ?: ""
        val endStr = body.optClean("end_time") ?: ""
        val outFmt = body.optClean("output_format") ?: "same"
        val accurate = body.optBoolean("accurate", false)
        val outName = body.optClean("output_name") ?: ""

        val src = safeCategoryFile(category, filename)
        val startSec = parseTimestamp(startStr)
        val endSec = parseTimestamp(endStr)
        if (endSec <= startSec) throw IllegalArgumentException("Thời gian kết thúc phải lớn hơn thời gian bắt đầu.")
        val dur = endSec - startSec

        val outExt = when {
            outFmt == "mp3" -> "mp3"
            outFmt == "gif" -> {
                if (category == "mp3") throw IllegalArgumentException("Không thể xuất MP3 thành ảnh động GIF.")
                if (dur > 30.0) throw IllegalArgumentException("Đoạn cắt GIF tối đa 30 giây để file nhẹ và gửi mượt.")
                "gif"
            }
            outFmt == "same" && category == "mp3" -> "mp3"
            else -> {
                if (category == "mp3") throw IllegalArgumentException("Không thể xuất MP3 thành video MP4.")
                "mp4"
            }
        }
        val destCat = when (outExt) {
            "mp3" -> "mp3"
            "gif" -> "gif"
            else -> "video"
        }
        val destDir = categoryDir(destCat)!!
        val stem = if (outName.isNotBlank()) sanitizeFilename(outName, 90)
        else "${sanitizeFilename(src.nameWithoutExtension, 75)} [cut ${formatTsTag(startSec)}-${formatTsTag(endSec)}]"
        val dest = uniqueFile(destDir, "$stem.$outExt")

        val ffmpegBin = File(context.applicationInfo.nativeLibraryDir, "libffmpeg.so")
        if (!ffmpegBin.exists()) throw RuntimeException("Không tìm thấy libffmpeg.so trong ứng dụng.")

        val cmd = mutableListOf(ffmpegBin.absolutePath, "-y")
        if (outExt == "gif") {
            cmd += listOf(
                "-ss", "%.3f".format(Locale.US, startSec),
                "-t", "%.3f".format(Locale.US, dur),
                "-i", src.absolutePath,
                "-vf", "fps=15,scale=480:-1:flags=lanczos,split[s0][s1];[s0]palettegen=max_colors=128[p];[s1][p]paletteuse=dither=bayer",
                "-loop", "0",
                dest.absolutePath
            )
        } else if (outExt == "mp3") {
            if (category == "mp3" && !accurate) {
                cmd += listOf("-ss", "%.3f".format(Locale.US, startSec), "-t", "%.3f".format(Locale.US, dur), "-i", src.absolutePath, "-c", "copy", dest.absolutePath)
            } else {
                cmd += listOf("-ss", "%.3f".format(Locale.US, startSec), "-t", "%.3f".format(Locale.US, dur), "-i", src.absolutePath, "-vn", "-c:a", "libmp3lame", "-b:a", "320k", "-compression_level", "7", dest.absolutePath)
            }
        } else {
            if (accurate) {
                cmd += listOf("-ss", "%.3f".format(Locale.US, startSec), "-i", src.absolutePath, "-t", "%.3f".format(Locale.US, dur), "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", dest.absolutePath)
            } else {
                cmd += listOf("-ss", "%.3f".format(Locale.US, startSec), "-t", "%.3f".format(Locale.US, dur), "-i", src.absolutePath, "-c", "copy", "-avoid_negative_ts", "make_zero", "-movflags", "+faststart", dest.absolutePath)
            }
        }

        val pb = ProcessBuilder(cmd).redirectErrorStream(true)
        val ffmpegLibs = File(context.noBackupFilesDir, "youtubedl-android/packages/ffmpeg/usr/lib").absolutePath
        pb.environment()["LD_LIBRARY_PATH"] = "$ffmpegLibs:${context.applicationInfo.nativeLibraryDir}"
        val proc = pb.start()
        val output = proc.inputStream.bufferedReader().readText()
        val code = proc.waitFor()
        if (code != 0 || !dest.exists() || dest.length() < 512) {
            dest.delete()
            throw RuntimeException("Cắt file thất bại: ${output.takeLast(250)}")
        }

        publishToPublicDownloads(dest, destCat, null)
        val pubLabel = when (destCat) {
            "mp3" -> "MP3"
            "gif" -> "GIF"
            else -> "Video"
        }
        return JSONObject().apply {
            put("category", destCat)
            put("name", dest.name)
            put("display_name", dest.name)
            put("ext", outExt)
            put("size", formatBytes(dest.length()))
            put("folder", "Download/SocialMediaStudio/$pubLabel")
        }
    }

    fun listFiles(category: String, query: String): JSONObject {
        val search = query.trim().lowercase(Locale.ROOT)
        val counts = mutableMapOf("all" to 0, "video" to 0, "mp3" to 0, "gif" to 0, "subtitles" to 0, "thumbnails" to 0)
        val collected = mutableListOf<Pair<Long, JSONObject>>()

        val cats = mapOf(
            "video" to (videoDir to setOf("mp4", "webm", "mkv", "mov")),
            "mp3" to (mp3Dir to setOf("mp3", "m4a", "wav", "ogg")),
            "gif" to (gifDir to setOf("gif")),
            "subtitles" to (subDir to setOf("srt", "vtt")),
            "thumbnails" to (thumbDir to setOf("jpg", "jpeg", "png", "webp"))
        )

        for ((cat, pair) in cats) {
            val (dir, exts) = pair
            dir.walkTopDown().filter { it.isFile && it.extension.lowercase(Locale.ROOT) in exts }.forEach { f ->
                counts[cat] = (counts[cat] ?: 0) + 1
                counts["all"] = (counts["all"] ?: 0) + 1
                val rel = f.relativeTo(dir).path.replace("\\", "/")
                if ((category == "all" || category == cat) && (search.isBlank() || rel.lowercase(Locale.ROOT).contains(search))) {
                    val parentRel = f.parentFile?.relativeTo(dir)?.path?.replace("\\", "/") ?: ""
                    val pubCat = when (cat) {
                        "mp3" -> "MP3"
                        "gif" -> "GIF"
                        "subtitles" -> "Subtitles"
                        "thumbnails" -> "Thumbnails"
                        else -> "Video"
                    }
                    val folderLabel = if (parentRel.isBlank() || parentRel == ".") "Download/SocialMediaStudio/$pubCat"
                    else "Download/SocialMediaStudio/$pubCat/$parentRel"
                    collected.add(
                        f.lastModified() to JSONObject().apply {
                            put("category", cat)
                            put("folder", folderLabel)
                            put("name", rel)
                            put("display_name", f.name)
                            put("ext", f.extension.lowercase(Locale.ROOT))
                            put("size_bytes", f.length())
                            put("size", formatBytes(f.length()))
                            put("modified_at", dateFmt.format(Date(f.lastModified())))
                        }
                    )
                }
            }
        }
        collected.sortByDescending { it.first }
        return JSONObject().apply {
            put("counts", JSONObject(counts as Map<*, *>))
            put("files", JSONArray(collected.map { it.second }))
        }
    }

    fun safeCategoryFile(category: String, relPath: String): File {
        val base = categoryDir(category)?.canonicalFile
            ?: throw IllegalArgumentException("Danh mục không hợp lệ.")
        if (relPath.isBlank() || relPath.contains("\\") || relPath.startsWith("/") || relPath.contains("..")) {
            throw IllegalArgumentException("Đường dẫn file không hợp lệ.")
        }
        val target = File(base, relPath).canonicalFile
        if (!target.path.startsWith(base.path + File.separator) || !target.isFile) {
            throw NoSuchElementException("Không tìm thấy file.")
        }
        return target
    }

    fun deleteFile(category: String, relPath: String): JSONObject {
        val f = safeCategoryFile(category, relPath)
        val parent = f.parentFile
        f.delete()
        val base = categoryDir(category)!!.canonicalFile
        if (parent != null && parent.canonicalFile != base && (parent.listFiles()?.isEmpty() == true)) {
            parent.delete()
        }
        return JSONObject().put("deleted", relPath)
    }

    fun shareFile(category: String, relPath: String): JSONObject {
        val f = safeCategoryFile(category, relPath)
        val uri = FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", f)
        val mime = when (f.extension.lowercase(Locale.ROOT)) {
            "mp3" -> "audio/mpeg"
            "gif" -> "image/gif"
            "jpg", "jpeg" -> "image/jpeg"
            "png" -> "image/png"
            "srt", "vtt" -> "text/plain"
            else -> "video/mp4"
        }
        val intent = Intent(Intent.ACTION_SEND).apply {
            type = mime
            putExtra(Intent.EXTRA_STREAM, uri)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        val chooser = Intent.createChooser(intent, "Chia sẻ / Mở file").apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        context.startActivity(chooser)
        return JSONObject().put("status", "shared")
    }

    private fun publishToPublicDownloads(src: File, category: String, subfolder: String?) {
        val pubCat = when (category) {
            "mp3" -> "MP3"
            "gif" -> "GIF"
            "subtitles" -> "Subtitles"
            "thumbnails" -> "Thumbnails"
            else -> "Video"
        }
        val mime = when (src.extension.lowercase(Locale.ROOT)) {
            "mp3" -> "audio/mpeg"
            "gif" -> "image/gif"
            "jpg", "jpeg" -> "image/jpeg"
            "png" -> "image/png"
            "srt", "vtt" -> "text/plain"
            else -> "video/mp4"
        }
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                val relDir = buildString {
                    append(Environment.DIRECTORY_DOWNLOADS)
                    append("/SocialMediaStudio/")
                    append(pubCat)
                    if (!subfolder.isNullOrBlank()) append("/${sanitizeFilename(subfolder, 65)}")
                }
                val cv = ContentValues().apply {
                    put(MediaStore.Downloads.DISPLAY_NAME, src.name)
                    put(MediaStore.Downloads.MIME_TYPE, mime)
                    put(MediaStore.Downloads.RELATIVE_PATH, relDir)
                    put(MediaStore.Downloads.IS_PENDING, 1)
                }
                val resolver = context.contentResolver
                val itemUri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, cv)
                if (itemUri != null) {
                    resolver.openOutputStream(itemUri)?.use { out ->
                        src.inputStream().use { inp -> inp.copyTo(out) }
                    }
                    cv.clear()
                    cv.put(MediaStore.Downloads.IS_PENDING, 0)
                    resolver.update(itemUri, cv, null, null)
                }
            } else {
                @Suppress("DEPRECATION")
                val pubBase = File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS), "SocialMediaStudio/$pubCat")
                val pubDir = if (!subfolder.isNullOrBlank()) File(pubBase, sanitizeFilename(subfolder, 65)) else pubBase
                pubDir.mkdirs()
                val dest = uniqueFile(pubDir, src.name)
                src.copyTo(dest, overwrite = true)
                MediaScannerConnection.scanFile(context, arrayOf(dest.absolutePath), arrayOf(mime), null)
            }
        } catch (_: Exception) {
            // App-internal copy always succeeds even if public export is restricted
        }
    }

    private fun saveThumbnailFile(thumbUrl: String, title: String, vidId: String, platform: String): File? {
        if (thumbUrl.isBlank()) return null
        val urls = mutableListOf(thumbUrl)
        if (platform == "youtube" && vidId.isNotBlank()) {
            urls.add(0, "https://i.ytimg.com/vi/$vidId/maxresdefault.jpg")
        }
        var bytes: ByteArray? = null
        for (u in urls) {
            try {
                val req = Request.Builder().url(u).header("User-Agent", UA).build()
                httpClient.newCall(req).execute().use { resp ->
                    if (resp.isSuccessful) {
                        val b = resp.body?.bytes()
                        if (b != null && b.size > 1024) {
                            bytes = b
                        }
                    }
                }
                if (bytes != null) break
            } catch (_: Exception) {
            }
        }
        val raw = bytes ?: return null
        val tag = if (vidId.isNotBlank()) " [$vidId]" else ""
        val dest = uniqueFile(thumbDir, "${sanitizeFilename(title, 80)}$tag.jpg")
        dest.writeBytes(raw)
        return dest
    }

    private fun resolveThreadsPost(url: String): JSONObject {
        val uri = Uri.parse(url)
        val parts = (uri.path ?: "").split("/").filter { it.isNotBlank() }
        val author = parts.firstOrNull { it.startsWith("@") } ?: "Threads"
        val postId = parts.lastOrNull() ?: UUID.randomUUID().toString().take(8)

        val candidates = mutableListOf(url)
        if (url.contains("threads.net")) candidates.add(url.replace("threads.net", "threads.com"))
        else if (url.contains("threads.com")) candidates.add(url.replace("threads.com", "threads.net"))

        var htmlStr = ""
        for (c in candidates) {
            try {
                val req = Request.Builder().url(c).header("User-Agent", UA).header("Accept-Language", "en-US,en;q=0.9").build()
                httpClient.newCall(req).execute().use { resp ->
                    if (resp.isSuccessful) {
                        htmlStr = resp.body?.string() ?: ""
                    }
                }
                if (htmlStr.isNotBlank()) break
            } catch (_: Exception) {
            }
        }
        if (htmlStr.isBlank()) throw RuntimeException("Không thể tải bài viết Threads công khai.")

        val title = extractMeta(htmlStr, "og:title") ?: extractMeta(htmlStr, "og:description") ?: "Threads $author $postId"
        val thumb = extractMeta(htmlStr, "og:image") ?: ""
        var videoUrl = extractMeta(htmlStr, "og:video:secure_url") ?: extractMeta(htmlStr, "og:video") ?: ""
        if (videoUrl.isBlank()) {
            val vv = Regex(""""video_versions"\s*:\s*\[(.*?)\]""", RegexOption.DOT_MATCHES_ALL).find(htmlStr)?.groupValues?.get(1)
            if (vv != null) {
                val m = Regex(""""url"\s*:\s*"(https?:\\?/\\?/[^"]+)"""").find(vv)
                if (m != null) videoUrl = unescapeJsonUrl(m.groupValues[1])
            }
        }
        if (videoUrl.isBlank()) {
            val m = Regex(""""(https?:\\?/\\?/[^"]*(?:cdninstagram|fbcdn)[^"]*\.mp4[^"]*)"""").find(htmlStr)
            if (m != null) videoUrl = unescapeJsonUrl(m.groupValues[1])
        }
        return JSONObject().apply {
            put("id", postId)
            put("title", title)
            put("uploader", author)
            put("thumbnail", thumb)
            put("video_url", videoUrl)
        }
    }

    private fun extractMeta(page: String, prop: String): String? {
        val esc = Regex.escape(prop)
        val p1 = Regex("""<meta[^>]+(?:property|name)=["']$esc["'][^>]+content=["']([^"']+)["']""", RegexOption.IGNORE_CASE)
        val p2 = Regex("""<meta[^>]+content=["']([^"']+)["'][^>]+(?:property|name)=["']$esc["']""", RegexOption.IGNORE_CASE)
        val raw = p1.find(page)?.groupValues?.get(1) ?: p2.find(page)?.groupValues?.get(1) ?: return null
        return Html.fromHtml(raw, Html.FROM_HTML_MODE_LEGACY).toString().trim()
    }

    private fun unescapeJsonUrl(s: String): String =
        s.replace("\\/", "/").replace("\\u0026", "&").replace("\\u0025", "%").replace("&amp;", "&")

    private fun firstEntry(obj: JSONObject): JSONObject {
        if (obj.optString("_type") == "playlist") {
            val entries = obj.optJSONArray("entries")
            if (entries != null && entries.length() > 0) {
                return entries.optJSONObject(0) ?: obj
            }
        }
        return obj
    }

    private fun extractResolutions(info: JSONObject): JSONArray {
        val fmts = info.optJSONArray("formats") ?: return JSONArray(listOf(1080, 720, 480, 360))
        val std = setOf(2160, 1440, 1080, 720, 480, 360)
        val found = sortedSetOf<Int>(compareByDescending { it })
        for (i in 0 until fmts.length()) {
            val f = fmts.optJSONObject(i) ?: continue
            val vc = f.optString("vcodec")
            if (vc.isBlank() || vc == "none") continue
            val h = f.optInt("height", 0)
            val w = f.optInt("width", 0)
            val shortEdge = if (w > 0 && h > 0) minOf(h, w) else h
            if (h in std) found.add(h) else if (shortEdge in std) found.add(shortEdge)
        }
        return if (found.isEmpty()) JSONArray(listOf(1080, 720, 480, 360)) else JSONArray(found.toList())
    }

    private fun extractChapters(info: JSONObject, totalDur: Double): Pair<JSONArray, String> {
        val native = info.optJSONArray("chapters")
        if (native != null && native.length() > 0) {
            val out = JSONArray()
            for (i in 0 until native.length()) {
                val ch = native.optJSONObject(i) ?: continue
                val s = ch.optDouble("start_time", -1.0)
                if (s < 0) continue
                val eRaw = ch.optDouble("end_time", -1.0)
                val e = if (eRaw > s) eRaw else if (totalDur > s) totalDur else -1.0
                out.put(
                    JSONObject().apply {
                        put("index", out.length() + 1)
                        put("title", ch.optString("title", "Đoạn ${out.length() + 1}").trim().take(120))
                        put("start_str", formatDuration(s))
                        put("end_str", if (e > s) formatDuration(e) else "")
                        put("duration_str", if (e > s) formatDuration(e - s) else "")
                    }
                )
            }
            if (out.length() > 0) return out to "chapters"
        }
        val desc = parseTimestampsFromText(info.optString("description"), totalDur)
        if (desc.length() > 0) return desc to "description"
        return JSONArray() to ""
    }

    fun parseTimestampsFromText(text: String, totalDur: Double): JSONArray {
        if (text.isBlank()) return JSONArray()
        val tsRegex = Regex("""(?<!\d)(\d{1,2}:\d{2}(?::\d{2})?)(?!\d)""")
        val raw = mutableListOf<Pair<Double, String>>()
        val seen = hashSetOf<Int>()

        for (line in text.lines()) {
            val clean = line.trim()
            if (clean.isBlank()) continue
            var chosenSec: Double? = null
            var chosenMatch: MatchResult? = null
            for (m in tsRegex.findAll(clean)) {
                val sec = tsToSecSafe(m.groupValues[1])
                if (sec != null && (totalDur <= 0.0 || sec < totalDur)) {
                    chosenSec = sec
                    chosenMatch = m
                    break
                }
            }
            if (chosenSec == null || chosenMatch == null) continue
            if (!seen.add(chosenSec.toInt())) continue

            val before = clean.substring(0, chosenMatch.range.first).trim()
                .replace(Regex("""^\d{1,3}[.\)\-\]]\s*"""), "")
                .trim(' ', '-', '–', '—', '|', ':', '•', '·', '[', ']', '(', ')')
            val after = clean.substring(chosenMatch.range.last + 1).trim()
                .trim(' ', '-', '–', '—', '|', ':', '•', '·', '[', ']', '(', ')')
                .replace(Regex("""^\d{1,2}:\d{2}(?::\d{2})?\s*[-–—|:•·]*\s*"""), "")
                .trim()
            val label = (if (after.length >= before.length) after else before)
                .ifBlank { "Đoạn ${formatDuration(chosenSec)}" }
                .take(120)
            raw.add(chosenSec to label)
        }
        if (raw.size < 2) return JSONArray()
        raw.sortBy { it.first }
        val out = JSONArray()
        for (i in raw.indices) {
            val (s, title) = raw[i]
            val e = when {
                i + 1 < raw.size -> raw[i + 1].first
                totalDur > s -> totalDur
                else -> -1.0
            }
            if (e > 0 && e <= s) continue
            out.put(
                JSONObject().apply {
                    put("index", out.length() + 1)
                    put("title", title)
                    put("start_str", formatDuration(s))
                    put("end_str", if (e > s) formatDuration(e) else "")
                    put("duration_str", if (e > s) formatDuration(e - s) else "")
                }
            )
        }
        return out
    }

    private fun tsToSecSafe(tok: String): Double? {
        val parts = tok.split(":").mapNotNull { it.toIntOrNull() }
        return when (parts.size) {
            2 -> if (parts[1] < 60) (parts[0] * 60 + parts[1]).toDouble() else null
            3 -> if (parts[1] < 60 && parts[2] < 60) (parts[0] * 3600 + parts[1] * 60 + parts[2]).toDouble() else null
            else -> null
        }
    }

    private fun parseTimestamp(raw: String): Double {
        val t = raw.trim()
        t.toDoubleOrNull()?.let { if (it >= 0) return it }
        val parts = t.split(":").map { it.toDoubleOrNull() ?: throw IllegalArgumentException("Thời gian không hợp lệ: $raw") }
        return when (parts.size) {
            2 -> parts[0] * 60 + parts[1]
            3 -> parts[0] * 3600 + parts[1] * 60 + parts[2]
            else -> throw IllegalArgumentException("Dùng định dạng MM:SS hoặc HH:MM:SS")
        }
    }

    private fun extractSpeedFromLine(line: String): String {
        val m = Regex("""at\s+([0-9.]+[KMG]i?B/s)""").find(line)
        if (m != null) return m.groupValues[1]
        val m2 = Regex("""DL:([0-9.]+[KMG]i?B)""").find(line)
        if (m2 != null) return "${m2.groupValues[1]}/s"
        return ""
    }

    private fun updateJob(jobId: String, persist: Boolean, block: JSONObject.() -> Unit) {
        val now = System.currentTimeMillis()
        var snapshot: String? = null
        synchronized(jobsLock) {
            val j = jobs[jobId] ?: return
            j.block()
            j.put("updated_at", now)
            if (persist || now - (lastPersistAt[jobId] ?: 0L) >= 2000L) {
                lastPersistAt[jobId] = now
                snapshot = buildJobsJsonLocked()
            }
        }
        if (snapshot != null) writeTextAtomic(jobsFile, snapshot!!)
    }

    private fun syncForegroundService() {
        val active = synchronized(jobsLock) {
            jobs.values.filter { it.optString("status") in setOf("queued", "downloading", "processing") }
                .map { it.optString("title") to it.optDouble("progress", 0.0).toInt() }
        }
        if (active.isEmpty()) {
            DownloadService.stop(context)
        } else {
            val first = active.first()
            val title = if (active.size == 1) first.first else "Đang tải ${active.size} tác vụ..."
            val text = "${first.first} (${first.second}%)"
            DownloadService.update(context, title, text, first.second)
        }
    }

    private fun buildJobsJsonLocked(): String {
        val root = JSONObject()
        for ((k, v) in jobs) root.put(k, v)
        return root.toString()
    }

    private fun persistJobsLocked() {
        val text = buildJobsJsonLocked()
        writeTextAtomic(jobsFile, text)
    }

    private fun writeTextAtomic(file: File, content: String) {
        synchronized(persistLock) {
            try {
                val tmp = File(file.parentFile, "${file.name}.tmp")
                tmp.writeText(content, Charsets.UTF_8)
                if (!tmp.renameTo(file)) {
                    file.writeText(content, Charsets.UTF_8)
                    tmp.delete()
                }
            } catch (_: Exception) {
            }
        }
    }

    private fun loadSettings() {
        if (!settingsFile.exists()) return
        try {
            val obj = JSONObject(settingsFile.readText(Charsets.UTF_8))
            autoResumeOnStart = obj.optBoolean("auto_resume_on_start", true)
            pcOtaUrl = obj.optClean("pc_ota_url") ?: ""
            pcChannelUrl = obj.optClean("pc_channel_url") ?: ""
            pcLanUrl = obj.optClean("pc_lan_url") ?: ""
            appliedApkSha256 = obj.optClean("applied_apk_sha256") ?: ""
        } catch (_: Exception) {
        }
    }

    private fun extractCanonicalMediaKey(url: String, platform: String? = null): String {
        val raw = url.trim()
        return try {
            val uri = Uri.parse(raw)
            val host = (uri.host ?: "").lowercase(Locale.ROOT)
                .removePrefix("www.")
                .removePrefix("m.")
                .removePrefix("mobile.")
            val path = (uri.path ?: "").trimEnd('/')
            if (host == "youtube.com" || host == "music.youtube.com" || host == "youtu.be") {
                var vid: String? = null
                if (host == "youtu.be") {
                    vid = uri.pathSegments.firstOrNull()
                } else {
                    vid = uri.getQueryParameter("v")
                    if (vid.isNullOrBlank()) {
                        val m = Regex("^/(?:shorts|embed|live)/([A-Za-z0-9_-]{6,20})").find(path)
                        vid = m?.groupValues?.getOrNull(1)
                    }
                }
                if (!vid.isNullOrBlank()) return "youtube:$vid"
            }
            val drop = setOf(
                "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
                "si", "feature", "fbclid", "igshid", "t", "s", "pp", "ref", "ref_src",
                "share_id", "is_from_webapp", "sender_device", "rdid", "share_url"
            )
            val kept = uri.queryParameterNames
                .filter { it.lowercase(Locale.ROOT) !in drop }
                .sorted()
                .mapNotNull { k -> uri.getQueryParameter(k)?.let { v -> "$k=$v" } }
            val qstr = if (kept.isNotEmpty()) "?" + kept.joinToString("&") else ""
            "${platform ?: host}:$host$path$qstr"
        } catch (_: Exception) {
            raw.lowercase(Locale.ROOT)
        }
    }

    private fun loadHistoryArray(): JSONArray {
        synchronized(historyLock) {
            if (!historyFile.exists()) return JSONArray()
            return try {
                JSONArray(historyFile.readText(Charsets.UTF_8))
            } catch (_: Exception) {
                JSONArray()
            }
        }
    }

    private fun recordDownloadHistory(
        url: String,
        platform: String,
        mediaType: String,
        category: String,
        filename: String,
        title: String,
        fileSize: String,
        isTrim: Boolean
    ) {
        val key = extractCanonicalMediaKey(url, platform)
        val entry = JSONObject().apply {
            put("key", key)
            put("url", url)
            put("platform", platform)
            put("media_type", mediaType)
            put("category", category)
            put("filename", filename)
            put("title", title)
            put("file_size", fileSize)
            put("is_trim", isTrim)
            put("downloaded_at", SimpleDateFormat("dd/MM/yyyy HH:mm", Locale.getDefault()).format(Date()))
            put("timestamp", System.currentTimeMillis())
        }
        synchronized(historyLock) {
            val prev = if (historyFile.exists()) {
                try { JSONArray(historyFile.readText(Charsets.UTF_8)) } catch (_: Exception) { JSONArray() }
            } else JSONArray()
            val list = ArrayList<JSONObject>()
            for (i in 0 until prev.length()) {
                val it = prev.optJSONObject(i) ?: continue
                if (it.optString("key") == key && it.optString("media_type") == mediaType && it.optString("filename") == filename) {
                    continue
                }
                list.add(it)
            }
            list.add(entry)
            val trimmed = if (list.size > 400) list.subList(list.size - 400, list.size) else list
            val arr = JSONArray()
            for (it in trimmed) arr.put(it)
            try { writeTextAtomic(historyFile, arr.toString()) } catch (_: Exception) {}
        }
    }

    fun findDuplicateDownload(url: String, mediaType: String?): JSONObject? {
        val key = try {
            val (clean, plat) = validateUrl(url)
            extractCanonicalMediaKey(clean, plat)
        } catch (_: Exception) {
            extractCanonicalMediaKey(url, null)
        }
        val arr = loadHistoryArray()
        for (i in arr.length() - 1 downTo 0) {
            val it = arr.optJSONObject(i) ?: continue
            if (it.optBoolean("is_trim", false)) continue
            if (it.optString("key") != key) continue
            val cat = it.optString("category")
            if (mediaType != null && cat != "gif" && it.optString("media_type") != mediaType) continue
            val fname = it.optString("filename")
            if (fname.isBlank()) continue
            val dir = categoryDir(cat) ?: continue
            val f = File(dir, fname)
            if (f.exists() && f.isFile) {
                return JSONObject(it.toString()).apply { put("exists", true) }
            }
        }
        return null
    }

    fun getHistory(): JSONObject {
        val arr = loadHistoryArray()
        val rev = JSONArray()
        for (i in arr.length() - 1 downTo maxOf(0, arr.length() - 100)) {
            arr.optJSONObject(i)?.let { rev.put(it) }
        }
        return JSONObject().apply {
            put("count", arr.length())
            put("items", rev)
        }
    }

    fun clearHistory(): JSONObject {
        synchronized(historyLock) {
            if (historyFile.exists()) historyFile.delete()
        }
        return JSONObject().put("status", "cleared")
    }

    private fun saveSettings() {
        val obj = JSONObject().apply {
            put("auto_resume_on_start", autoResumeOnStart)
            put("pc_ota_url", pcOtaUrl)
            put("pc_channel_url", pcChannelUrl)
            put("pc_lan_url", pcLanUrl)
            put("applied_apk_sha256", appliedApkSha256)
        }
        writeTextAtomic(settingsFile, obj.toString())
    }

    private fun loadPersistedJobs() {
        if (!jobsFile.exists()) return
        try {
            val obj = JSONObject(jobsFile.readText(Charsets.UTF_8))
            synchronized(jobsLock) {
                val it = obj.keys()
                while (it.hasNext()) {
                    val id = it.next()
                    val j = obj.optJSONObject(id) ?: continue
                    if (j.optString("url").isBlank() || j.optString("media_type").isBlank()) continue
                    val pBytes = measurePartialBytes(id)
                    j.put("partial_size", if (pBytes > 0) formatBytes(pBytes) else "")
                    if (j.optString("status") in setOf("queued", "downloading", "processing")) {
                        j.put("status", "interrupted")
                        j.put("speed", "")
                        j.put("eta", "")
                        j.put("message", "Bị gián đoạn (đã giữ ${formatBytes(pBytes)}). Bấm Tiếp tục để tải tiếp.")
                    }
                    jobs[id] = j
                }
                persistJobsLocked()
            }
        } catch (_: Exception) {
        }
    }

    private fun cleanupOrphanedPartials() {
        val known = synchronized(jobsLock) { jobs.keys.toSet() }
        partialRoot.listFiles()?.forEach { dir ->
            if (dir.isDirectory && dir.name !in known) dir.deleteRecursively()
        }
    }

    private fun measurePartialBytes(jobId: String): Long {
        val dir = File(partialRoot, jobId)
        if (!dir.exists()) return 0L
        return dir.walkTopDown().filter { it.isFile }.sumOf { it.length() }
    }

    private fun uniqueFile(dir: File, name: String): File {
        var f = File(dir, name)
        if (!f.exists()) return f
        val base = f.nameWithoutExtension
        val ext = f.extension
        var idx = 1
        while (true) {
            f = File(dir, "$base ($idx).$ext")
            if (!f.exists()) return f
            idx++
        }
    }

    private fun sanitizeFilename(name: String, maxLen: Int): String {
        val c = name.replace(Regex("""[<>:"/\\|?*\x00-\x1F]"""), "_")
            .replace(Regex("""\s+"""), " ")
            .trim(' ', '.')
        return (c.ifBlank { "media" }).take(maxLen).trimEnd(' ', '.')
    }

    private fun formatDuration(sec: Double): String {
        val total = sec.toLong().coerceAtLeast(0L)
        val h = total / 3600
        val m = (total % 3600) / 60
        val s = total % 60
        return if (h > 0) "%d:%02d:%02d".format(h, m, s) else "%02d:%02d".format(m, s)
    }

    private fun formatTsTag(sec: Double): String {
        val total = sec.toLong().coerceAtLeast(0L)
        val h = total / 3600
        val m = (total % 3600) / 60
        val s = total % 60
        return if (h > 0) "%02dh%02dm%02ds".format(h, m, s) else "%02dm%02ds".format(m, s)
    }

    private fun formatBytes(bytes: Long): String {
        if (bytes <= 0L) return "0 B"
        val units = arrayOf("B", "KB", "MB", "GB")
        var v = bytes.toDouble()
        for (u in units) {
            if (v < 1024.0 || u == "GB") {
                return if (u == "B") "${v.toLong()} B" else String.format(Locale.US, "%.1f %s", v, u)
            }
            v /= 1024.0
        }
        return "$bytes B"
    }

    companion object {
        private const val UA = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"
        private const val CLOUD_MANIFEST_URL = "https://github.com/tatkhang15/social-media-studio/releases/download/latest/manifest.json"

        private val PLATFORM_HOSTS = mapOf(
            "youtube" to setOf("youtube.com", "youtu.be"),
            "twitter" to setOf("twitter.com", "x.com", "fxtwitter.com", "vxtwitter.com"),
            "instagram" to setOf("instagram.com", "instagr.am"),
            "tiktok" to setOf("tiktok.com"),
            "threads" to setOf("threads.net", "threads.com"),
            "reddit" to setOf("reddit.com", "redd.it", "v.redd.it"),
            "facebook" to setOf("facebook.com", "fb.watch", "fb.com", "fb.gg"),
            "gif" to setOf("tenor.com", "giphy.com", "gph.is")
        )

        private val PLATFORM_LABELS = mapOf(
            "youtube" to "YouTube",
            "facebook" to "Facebook",
            "twitter" to "X / Twitter",
            "instagram" to "Instagram",
            "tiktok" to "TikTok",
            "threads" to "Threads",
            "reddit" to "Reddit",
            "gif" to "GIF"
        )
    }
}
