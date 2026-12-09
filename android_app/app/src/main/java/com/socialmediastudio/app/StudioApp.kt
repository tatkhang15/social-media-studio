package com.socialmediastudio.app

import android.app.Application
import android.util.Log
import com.yausername.aria2c.Aria2c
import com.yausername.ffmpeg.FFmpeg
import com.yausername.youtubedl_android.YoutubeDL
import java.net.ServerSocket
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference
import kotlin.concurrent.thread

class StudioApp : Application() {

    lateinit var engine: DownloadEngine
        private set
    lateinit var apiServer: LocalApiServer
        private set
    var serverPort: Int = 18765
        private set

    val libsReady = AtomicBoolean(false)
    val libsStatus = AtomicReference("Đang khởi tạo yt-dlp, FFmpeg & aria2c...")
    val libsError = AtomicReference<String?>(null)

    override fun onCreate() {
        super.onCreate()
        instance = this

        engine = DownloadEngine(this)
        serverPort = findAvailablePort(18765)
        apiServer = LocalApiServer(this, engine, serverPort)
        try {
            apiServer.start(15_000, false)
        } catch (e: Exception) {
            Log.e(TAG, "Failed to start local server", e)
        }

        // Initialize native yt-dlp, FFmpeg, aria2c off the main thread
        thread(name = "init-native-libs", isDaemon = true) {
            try {
                libsStatus.set("Đang khởi tạo yt-dlp...")
                YoutubeDL.getInstance().init(this)
                libsStatus.set("Đang khởi tạo FFmpeg...")
                FFmpeg.getInstance().init(this)
                libsStatus.set("Đang khởi tạo tăng tốc aria2c...")
                try {
                    Aria2c.getInstance().init(this)
                } catch (e: Exception) {
                    Log.w(TAG, "Aria2c init optional warning", e)
                }
                libsReady.set(true)
                libsStatus.set("Sẵn sàng")
                engine.onNativeLibrariesReady()
            } catch (e: Exception) {
                Log.e(TAG, "Native library init failed", e)
                libsError.set(e.message ?: "Khởi tạo thư viện thất bại")
                libsStatus.set("Lỗi khởi tạo thư viện")
            }
        }
    }

    private fun findAvailablePort(preferred: Int): Int {
        for (p in intArrayOf(preferred, 18766, 18767, 0)) {
            try {
                ServerSocket(p).use { return it.localPort }
            } catch (_: Exception) {
            }
        }
        return preferred
    }

    companion object {
        private const val TAG = "StudioApp"
        lateinit var instance: StudioApp
            private set
    }
}
