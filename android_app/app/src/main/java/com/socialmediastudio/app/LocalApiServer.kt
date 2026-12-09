package com.socialmediastudio.app

import android.content.Context
import fi.iki.elonen.NanoHTTPD
import org.json.JSONObject
import java.io.File
import java.io.FileInputStream
import java.io.FilterInputStream
import java.net.URLDecoder

class LocalApiServer(
    private val context: Context,
    private val engine: DownloadEngine,
    port: Int
) : NanoHTTPD("127.0.0.1", port) {

    override fun serve(session: IHTTPSession): Response {
        val uri = session.uri ?: "/"
        val method = session.method
        return try {
            when {
                method == Method.GET && (uri == "/" || uri == "/index.html") -> {
                    val otaHtml = File(context.filesDir, "ota/index.html")
                    val html = if (otaHtml.exists() && otaHtml.length() > 500) {
                        otaHtml.readText(Charsets.UTF_8)
                    } else {
                        context.assets.open("index.html").bufferedReader().use { it.readText() }
                    }
                    newFixedLengthResponse(Response.Status.OK, "text/html; charset=utf-8", html).noCache()
                }
                method == Method.GET && uri == "/api/health" -> jsonOk(engine.getHealth())
                method == Method.GET && uri == "/api/check-update" -> jsonOk(engine.checkForUpdates())
                method == Method.GET && uri == "/api/ota/status" -> jsonOk(engine.getOtaStatus())
                method == Method.POST && uri == "/api/ota/pair" -> {
                    val body = readJsonBody(session)
                    jsonOk(engine.setPcOtaUrl(body.optString("url")))
                }
                method == Method.POST && uri == "/api/ota/apply-ui" -> jsonOk(engine.applyPcUiUpdate())
                method == Method.POST && uri == "/api/ota/apply-apk" -> jsonOk(engine.startPcApkUpdate())
                method == Method.POST && uri == "/api/ota/install-apk" -> jsonOk(engine.triggerApkInstall())
                method == Method.POST && uri == "/api/settings" -> {
                    val body = readJsonBody(session)
                    jsonOk(engine.updateSettings(body.optBoolean("auto_resume_on_start", true)))
                }
                method == Method.POST && uri == "/api/update-ytdlp" -> jsonOk(engine.updateYtDlp())
                method == Method.POST && uri == "/api/info" -> {
                    val body = readJsonBody(session)
                    jsonOk(engine.getInfo(body.optString("url")))
                }
                method == Method.POST && uri == "/api/playlist" -> {
                    val body = readJsonBody(session)
                    jsonOk(engine.getPlaylist(body.optString("url")))
                }
                method == Method.POST && uri == "/api/chapters/comments" -> {
                    val body = readJsonBody(session)
                    jsonOk(engine.scanCommentChapters(body.optString("url")))
                }
                method == Method.POST && uri == "/api/thumbnail" -> {
                    val body = readJsonBody(session)
                    jsonOk(engine.downloadThumbnail(body.optString("url")))
                }
                method == Method.POST && uri == "/api/subtitles" -> {
                    val body = readJsonBody(session)
                    jsonOk(engine.downloadSubtitles(body.optString("url"), body.optString("lang", "vi,en")))
                }
                method == Method.POST && uri == "/api/download/batch" -> {
                    val body = readJsonBody(session)
                    jsonOk(engine.startBatchDownload(body))
                }
                method == Method.POST && uri == "/api/download" -> {
                    val body = readJsonBody(session)
                    jsonOk(engine.startDownload(body))
                }
                method == Method.GET && uri == "/api/jobs" -> {
                    newFixedLengthResponse(Response.Status.OK, "application/json; charset=utf-8", engine.listJobs().toString()).noCache()
                }
                method == Method.POST && uri == "/api/jobs/resume-all" -> jsonOk(engine.resumeAll())
                method == Method.POST && uri == "/api/jobs/clear" -> {
                    val body = readJsonBody(session)
                    jsonOk(engine.clearDoneJobs(body.optString("scope", "done")))
                }
                method == Method.POST && uri.startsWith("/api/jobs/") && uri.endsWith("/pause") -> {
                    val id = uri.removePrefix("/api/jobs/").removeSuffix("/pause")
                    jsonOk(engine.pauseJob(id))
                }
                method == Method.POST && uri.startsWith("/api/jobs/") && uri.endsWith("/resume") -> {
                    val id = uri.removePrefix("/api/jobs/").removeSuffix("/resume")
                    jsonOk(engine.resumeJob(id))
                }
                method == Method.DELETE && uri.startsWith("/api/jobs/") -> {
                    val id = uri.removePrefix("/api/jobs/")
                    jsonOk(engine.deleteJob(id))
                }
                method == Method.POST && uri == "/api/trim" -> {
                    val body = readJsonBody(session)
                    jsonOk(engine.trimMedia(body))
                }
                method == Method.GET && uri == "/api/files" -> {
                    val cat = session.parms["category"] ?: "all"
                    val q = session.parms["q"] ?: ""
                    jsonOk(engine.listFiles(cat, q))
                }
                method == Method.GET && uri == "/api/history" -> jsonOk(engine.getHistory())
                method == Method.DELETE && uri == "/api/history" -> jsonOk(engine.clearHistory())
                method == Method.POST && uri.startsWith("/api/share/") -> {
                    val (cat, rel) = splitCategoryPath(uri.removePrefix("/api/share/"))
                    jsonOk(engine.shareFile(cat, rel))
                }
                method == Method.DELETE && uri.startsWith("/api/files/") -> {
                    val (cat, rel) = splitCategoryPath(uri.removePrefix("/api/files/"))
                    jsonOk(engine.deleteFile(cat, rel))
                }
                method == Method.GET && uri.startsWith("/api/files/") -> {
                    val (cat, rel) = splitCategoryPath(uri.removePrefix("/api/files/"))
                    serveMediaFile(engine.safeCategoryFile(cat, rel), session.headers["range"])
                }
                else -> jsonError(Response.Status.NOT_FOUND, "Không tìm thấy đường dẫn API.")
            }
        } catch (e: IllegalArgumentException) {
            jsonError(Response.Status.BAD_REQUEST, e.message ?: "Yêu cầu không hợp lệ.")
        } catch (e: NoSuchElementException) {
            jsonError(Response.Status.NOT_FOUND, e.message ?: "Không tìm thấy dữ liệu.")
        } catch (e: IllegalStateException) {
            jsonError(Response.Status.SERVICE_UNAVAILABLE, e.message ?: "Hệ thống đang khởi tạo.")
        } catch (e: Exception) {
            jsonError(Response.Status.INTERNAL_ERROR, e.message ?: "Có lỗi xảy ra.")
        }
    }

    private fun splitCategoryPath(tail: String): Pair<String, String> {
        val slash = tail.indexOf('/')
        if (slash <= 0 || slash == tail.lastIndex) {
            throw IllegalArgumentException("Đường dẫn file không hợp lệ.")
        }
        val cat = URLDecoder.decode(tail.substring(0, slash), "UTF-8")
        val rel = tail.substring(slash + 1).split("/").joinToString("/") { URLDecoder.decode(it, "UTF-8") }
        return cat to rel
    }

    private fun serveMediaFile(file: File, rangeHeader: String?): Response {
        val mime = when (file.extension.lowercase()) {
            "mp3" -> "audio/mpeg"
            "gif" -> "image/gif"
            "jpg", "jpeg" -> "image/jpeg"
            "png" -> "image/png"
            "webp" -> "image/webp"
            "srt", "vtt" -> "text/plain; charset=utf-8"
            else -> "video/mp4"
        }
        val fileLen = file.length()
        if (rangeHeader != null && rangeHeader.startsWith("bytes=")) {
            val parts = rangeHeader.removePrefix("bytes=").split("-")
            val start = parts[0].toLongOrNull() ?: 0L
            val end = (if (parts.size > 1 && parts[1].isNotBlank()) parts[1].toLongOrNull() else null)
                ?.coerceAtMost(fileLen - 1) ?: (fileLen - 1)
            if (start < 0 || start > end || start >= fileLen) {
                return newFixedLengthResponse(Response.Status.RANGE_NOT_SATISFIABLE, MIME_PLAINTEXT, "")
                    .apply { addHeader("Content-Range", "bytes */$fileLen") }
            }
            val chunkLen = end - start + 1
            val fis = FileInputStream(file)
            fis.skip(start)
            val limited = object : FilterInputStream(fis) {
                private var remaining = chunkLen
                override fun read(): Int {
                    if (remaining <= 0) return -1
                    val b = super.read()
                    if (b != -1) remaining--
                    return b
                }
                override fun read(b: ByteArray, off: Int, len: Int): Int {
                    if (remaining <= 0) return -1
                    val toRead = minOf(len.toLong(), remaining).toInt()
                    val r = super.read(b, off, toRead)
                    if (r > 0) remaining -= r
                    return r
                }
            }
            return newFixedLengthResponse(Response.Status.PARTIAL_CONTENT, mime, limited, chunkLen).apply {
                addHeader("Accept-Ranges", "bytes")
                addHeader("Content-Range", "bytes $start-$end/$fileLen")
            }
        }
        return newFixedLengthResponse(Response.Status.OK, mime, FileInputStream(file), fileLen).apply {
            addHeader("Accept-Ranges", "bytes")
        }
    }

    private fun readJsonBody(session: IHTTPSession): JSONObject {
        val map = HashMap<String, String>()
        session.parseBody(map)
        val raw = map["postData"] ?: "{}"
        return if (raw.isBlank()) JSONObject() else JSONObject(raw)
    }

    private fun jsonOk(obj: JSONObject): Response =
        newFixedLengthResponse(Response.Status.OK, "application/json; charset=utf-8", obj.toString()).noCache()

    private fun jsonError(status: Response.Status, detail: String): Response =
        newFixedLengthResponse(status, "application/json; charset=utf-8", JSONObject().put("detail", detail).toString()).noCache()

    private fun Response.noCache(): Response {
        addHeader("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        return this
    }
}
