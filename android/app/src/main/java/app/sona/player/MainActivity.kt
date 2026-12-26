package app.sona.player

import android.Manifest
import android.annotation.SuppressLint
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.media.MediaCodec
import android.media.MediaExtractor
import android.media.MediaFormat
import android.media.MediaMetadataRetriever
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.MediaStore
import android.util.Base64
import android.webkit.JavascriptInterface
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.result.IntentSenderRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.nio.ByteOrder
import kotlin.math.sqrt

class MainActivity : AppCompatActivity() {
    private lateinit var webView: WebView
    private var filePathCallback: ValueCallback<Array<Uri>>? = null
    private var scClientId: String? = null

    private val filePickerLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { result ->
        val uris = if (result.resultCode == RESULT_OK) {
            WebChromeClient.FileChooserParams.parseResult(result.resultCode, result.data)
        } else null
        filePathCallback?.onReceiveValue(uris)
        filePathCallback = null
    }

    private val permLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { _ -> }

    private val deleteLauncher = registerForActivityResult(
        ActivityResultContracts.StartIntentSenderForResult()
    ) { _ -> }

    private fun fetchUrl(urlStr: String, headers: Map<String, String> = emptyMap()): Pair<Int, String> {
        val conn = (URL(urlStr).openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 5000
            readTimeout = 6000
            instanceFollowRedirects = true
            setRequestProperty("User-Agent", "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/124.0 Mobile Safari/537.36")
            headers.forEach { (k, v) -> setRequestProperty(k, v) }
        }
        val code = conn.responseCode
        val stream = if (code in 200..299) conn.inputStream else conn.errorStream
        val body = stream?.bufferedReader(Charsets.UTF_8)?.use { it.readText() } ?: ""
        return code to body
    }

    private fun ensureSoundCloudClientId(): String {
        scClientId?.let { if (it.isNotBlank()) return it }
        try {
            val (_, html) = fetchUrl("https://soundcloud.com")
            val scriptRegex = Regex("""https://a-v2\.sndcdn\.com/assets/[^"']+\.js""")
            val scripts = scriptRegex.findAll(html).map { it.value }.toList().reversed()
            val cidRegex = Regex("""client_id\s*:\s*["']([a-zA-Z0-9]{20,40})["']""")
            for (jsUrl in scripts.take(6)) {
                val (code, jsBody) = fetchUrl(jsUrl)
                if (code == 200) {
                    val m = cidRegex.find(jsBody)
                    if (m != null) {
                        scClientId = m.groupValues[1]
                        return scClientId!!
                    }
                }
            }
        } catch (_: Exception) {}
        return ""
    }

    inner class SonaBridge {
        @JavascriptInterface
        fun isAndroidStandalone(): Boolean = true

        @JavascriptInterface
        fun getAppVersion(): String = "1.6.8"

        @JavascriptInterface
        fun httpGet(urlStr: String, headersJson: String = "{}"): String {
            return try {
                val hdrMap = mutableMapOf<String, String>()
                if (headersJson.isNotBlank()) {
                    val hdrs = JSONObject(headersJson)
                    hdrs.keys().forEach { k -> hdrMap[k] = hdrs.optString(k, "") }
                }
                val (code, body) = fetchUrl(urlStr, hdrMap)
                JSONObject().apply {
                    put("status", code)
                    put("body", body)
                }.toString()
            } catch (e: Exception) {
                JSONObject().apply {
                    put("status", 0)
                    put("error", e.message ?: "network error")
                    put("body", "")
                }.toString()
            }
        }

        @JavascriptInterface
        fun extractAudioTags(uriStr: String): String {
            val mmr = MediaMetadataRetriever()
            return try {
                if (uriStr.startsWith("content://")) {
                    mmr.setDataSource(this@MainActivity, Uri.parse(uriStr))
                } else {
                    mmr.setDataSource(uriStr.removePrefix("file://"))
                }
                val rawTitle = mmr.extractMetadata(MediaMetadataRetriever.METADATA_KEY_TITLE) ?: ""
                val rawArtist = (mmr.extractMetadata(MediaMetadataRetriever.METADATA_KEY_ARTIST)
                    ?: mmr.extractMetadata(MediaMetadataRetriever.METADATA_KEY_ALBUMARTIST)
                    ?: "")
                val rawAlbum = mmr.extractMetadata(MediaMetadataRetriever.METADATA_KEY_ALBUM) ?: ""
                val title = if (rawTitle.equals("<unknown>", true)) "" else rawTitle.trim()
                val artist = if (rawArtist.equals("<unknown>", true)) "" else rawArtist.trim()
                val album = if (rawAlbum.equals("<unknown>", true)) "" else rawAlbum.trim()
                val durMs = mmr.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)?.toLongOrNull() ?: 0L
                val pic = mmr.embeddedPicture
                val picB64 = if (pic != null && pic.size >= 1000) {
                    "data:image/jpeg;base64," + Base64.encodeToString(pic, Base64.NO_WRAP)
                } else ""
                JSONObject().apply {
                    put("title", title)
                    put("artist", artist)
                    put("album", album)
                    put("duration", (durMs / 1000L).toInt())
                    put("cover_b64", picB64)
                }.toString()
            } catch (_: Exception) {
                "{}"
            } finally {
                try { mmr.release() } catch (_: Exception) {}
            }
        }

        @JavascriptInterface
        fun computeAudioEnvelope(uriStr: String): String {
            val extractor = MediaExtractor()
            return try {
                if (uriStr.startsWith("content://")) {
                    extractor.setDataSource(this@MainActivity, Uri.parse(uriStr), null)
                } else {
                    extractor.setDataSource(uriStr.removePrefix("file://"))
                }
                var audioIdx = -1
                var format: MediaFormat? = null
                for (i in 0 until extractor.trackCount) {
                    val fmt = extractor.getTrackFormat(i)
                    val mime = fmt.getString(MediaFormat.KEY_MIME) ?: ""
                    if (mime.startsWith("audio/")) {
                        audioIdx = i
                        format = fmt
                        break
                    }
                }
                if (audioIdx < 0 || format == null) return "{}"
                extractor.selectTrack(audioIdx)
                val durUs = if (format.containsKey(MediaFormat.KEY_DURATION)) format.getLong(MediaFormat.KEY_DURATION) else 0L
                val durSec = (durUs / 1_000_000.0).toInt().coerceAtLeast(1)
                val sampleRate = if (format.containsKey(MediaFormat.KEY_SAMPLE_RATE)) format.getInteger(MediaFormat.KEY_SAMPLE_RATE) else 44100
                val channels = if (format.containsKey(MediaFormat.KEY_CHANNEL_COUNT)) format.getInteger(MediaFormat.KEY_CHANNEL_COUNT) else 2
                val mime = format.getString(MediaFormat.KEY_MIME) ?: return "{}"

                val codec = MediaCodec.createDecoderByType(mime)
                codec.configure(format, null, null, 0)
                codec.start()

                val secRms = mutableListOf<Double>()
                var sumSq = 0.0
                var cnt = 0
                val samplesPerSec = sampleRate * channels
                val info = MediaCodec.BufferInfo()
                var eos = false
                var chunks = 0

                while (!eos && chunks < 2500) {
                    chunks++
                    val inIdx = codec.dequeueInputBuffer(5000)
                    if (inIdx >= 0) {
                        val buf = codec.getInputBuffer(inIdx)!!
                        val read = extractor.readSampleData(buf, 0)
                        if (read < 0) {
                            codec.queueInputBuffer(inIdx, 0, 0, 0, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
                            eos = true
                        } else {
                            codec.queueInputBuffer(inIdx, 0, read, extractor.sampleTime, 0)
                            extractor.advance()
                        }
                    }
                    var outIdx = codec.dequeueOutputBuffer(info, 5000)
                    while (outIdx >= 0) {
                        val outBuf = codec.getOutputBuffer(outIdx)!!
                        outBuf.order(ByteOrder.LITTLE_ENDIAN)
                        val shortBuf = outBuf.asShortBuffer()
                        while (shortBuf.hasRemaining()) {
                            val s = shortBuf.get().toDouble()
                            sumSq += s * s
                            cnt++
                            if (cnt >= samplesPerSec) {
                                secRms.add(sqrt(sumSq / cnt))
                                sumSq = 0.0
                                cnt = 0
                            }
                        }
                        codec.releaseOutputBuffer(outIdx, false)
                        outIdx = codec.dequeueOutputBuffer(info, 0)
                    }
                }
                codec.stop()
                codec.release()

                var startSec = 4.0
                var endSec = (durSec - 4).toDouble().coerceAtLeast(25.0)
                if (secRms.size >= 15) {
                    val sorted = secRms.filter { it > 50.0 }.sorted()
                    val med = if (sorted.isNotEmpty()) sorted[sorted.size / 2] else 500.0
                    val thresh = med * 0.28
                    val active = secRms.indices.filter { secRms[it] >= thresh }
                    if (active.isNotEmpty()) {
                        startSec = (active.first() + 1).toDouble().coerceAtLeast(2.0)
                        endSec = active.last().toDouble().coerceAtLeast(startSec + 20.0)
                    }
                }
                JSONObject().apply {
                    put("start_sec", startSec)
                    put("end_sec", endSec)
                    put("duration", durSec)
                }.toString()
            } catch (_: Exception) {
                "{}"
            } finally {
                try { extractor.release() } catch (_: Exception) {}
            }
        }

        @JavascriptInterface
        fun searchSoundCloud(query: String): String {
            return try {
                val cid = ensureSoundCloudClientId()
                if (cid.isBlank()) return "[]"
                val eq = URLEncoder.encode(query, "UTF-8")
                val url = "https://api-v2.soundcloud.com/search/tracks?q=$eq&client_id=$cid&limit=25"
                val (code, body) = fetchUrl(url)
                if (code != 200) return "[]"
                val col = JSONObject(body).optJSONArray("collection") ?: return "[]"
                val out = JSONArray()
                for (i in 0 until col.length()) {
                    val item = col.optJSONObject(i) ?: continue
                    val durSec = (item.optLong("duration", 0L) / 1000L).toInt()
                    if (durSec < 10) continue
                    val user = item.optJSONObject("user")
                    val art = (item.optString("artwork_url", "").ifBlank { user?.optString("avatar_url", "") ?: "" })
                        .replace("-large.", "-t500x500.")
                    out.put(JSONObject().apply {
                        put("title", item.optString("title", ""))
                        put("artist", user?.optString("username", "") ?: "")
                        put("album", "")
                        put("duration", durSec)
                        put("thumbnail", art)
                        put("url", item.optString("permalink_url", ""))
                        put("sc_id", item.optLong("id", 0L))
                        put("media", item.optJSONObject("media")?.toString() ?: "")
                        put("source", "SoundCloud")
                    })
                }
                out.toString()
            } catch (_: Exception) {
                "[]"
            }
        }

        @JavascriptInterface
        fun resolveSoundCloudStream(trackUrl: String): String {
            return try {
                val cid = ensureSoundCloudClientId()
                if (cid.isBlank()) return ""
                val enc = URLEncoder.encode(trackUrl, "UTF-8")
                val (c1, b1) = fetchUrl("https://api-v2.soundcloud.com/resolve?url=$enc&client_id=$cid")
                if (c1 != 200) return ""
                val obj = JSONObject(b1)
                val transcodings = obj.optJSONObject("media")?.optJSONArray("transcodings") ?: return ""
                var chosenUrl = ""
                for (i in 0 until transcodings.length()) {
                    val t = transcodings.optJSONObject(i) ?: continue
                    val proto = t.optJSONObject("format")?.optString("protocol", "") ?: ""
                    if (proto == "progressive") {
                        chosenUrl = t.optString("url", "")
                        break
                    }
                    if (chosenUrl.isBlank()) chosenUrl = t.optString("url", "")
                }
                if (chosenUrl.isBlank()) return ""
                val sep = if (chosenUrl.contains("?")) "&" else "?"
                val (c2, b2) = fetchUrl("$chosenUrl${sep}client_id=$cid")
                if (c2 != 200) return ""
                JSONObject(b2).optString("url", "")
            } catch (_: Exception) {
                ""
            }
        }

        @JavascriptInterface
        fun downloadAudioToLocal(streamUrl: String, trackId: String): String {
            return try {
                val dir = File(filesDir, "sona_tracks").apply { mkdirs() }
                val dest = File(dir, "$trackId.mp3")
                val conn = (URL(streamUrl).openConnection() as HttpURLConnection).apply {
                    connectTimeout = 15000
                    readTimeout = 30000
                    instanceFollowRedirects = true
                }
                if (conn.responseCode !in 200..299) return ""
                conn.inputStream.use { inp ->
                    dest.outputStream().use { out -> inp.copyTo(out) }
                }
                Uri.fromFile(dest).toString()
            } catch (_: Exception) {
                ""
            }
        }

        @JavascriptInterface
        fun scanDeviceAudio(): String {
            val out = JSONArray()
            val perm = if (Build.VERSION.SDK_INT >= 33) {
                Manifest.permission.READ_MEDIA_AUDIO
            } else {
                Manifest.permission.READ_EXTERNAL_STORAGE
            }
            if (ContextCompat.checkSelfPermission(this@MainActivity, perm) != PackageManager.PERMISSION_GRANTED) {
                runOnUiThread { permLauncher.launch(perm) }
                return JSONObject().apply {
                    put("permission_needed", true)
                    put("items", out)
                }.toString()
            }
            val projectionList = mutableListOf(
                MediaStore.Audio.Media._ID,
                MediaStore.Audio.Media.TITLE,
                MediaStore.Audio.Media.ARTIST,
                MediaStore.Audio.Media.ALBUM,
                MediaStore.Audio.Media.DURATION,
                MediaStore.Audio.Media.DISPLAY_NAME,
                MediaStore.Audio.Media.DATA,
                MediaStore.Audio.Media.IS_MUSIC,
                MediaStore.Audio.Media.MIME_TYPE
            )
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                projectionList.add(MediaStore.Audio.Media.RELATIVE_PATH)
            }
            val projection = projectionList.toTypedArray()
            val excluded = JSONArray()
            val selection = "${MediaStore.Audio.Media.DURATION} >= 15000 AND ${MediaStore.Audio.Media.IS_RINGTONE} == 0 AND ${MediaStore.Audio.Media.IS_NOTIFICATION} == 0 AND ${MediaStore.Audio.Media.IS_ALARM} == 0"
            contentResolver.query(
                MediaStore.Audio.Media.EXTERNAL_CONTENT_URI,
                projection,
                selection,
                null,
                "${MediaStore.Audio.Media.DATE_ADDED} DESC"
            )?.use { cursor ->
                val idCol = cursor.getColumnIndexOrThrow(MediaStore.Audio.Media._ID)
                val titleCol = cursor.getColumnIndexOrThrow(MediaStore.Audio.Media.TITLE)
                val artistCol = cursor.getColumnIndexOrThrow(MediaStore.Audio.Media.ARTIST)
                val albumCol = cursor.getColumnIndexOrThrow(MediaStore.Audio.Media.ALBUM)
                val durCol = cursor.getColumnIndexOrThrow(MediaStore.Audio.Media.DURATION)
                val nameCol = cursor.getColumnIndexOrThrow(MediaStore.Audio.Media.DISPLAY_NAME)
                val dataCol = cursor.getColumnIndex(MediaStore.Audio.Media.DATA)
                val isMusicCol = cursor.getColumnIndex(MediaStore.Audio.Media.IS_MUSIC)
                val mimeCol = cursor.getColumnIndex(MediaStore.Audio.Media.MIME_TYPE)
                val relCol = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                    cursor.getColumnIndex(MediaStore.Audio.Media.RELATIVE_PATH)
                } else -1
                while (cursor.moveToNext()) {
                    val id = cursor.getLong(idCol)
                    val fileName = (cursor.getString(nameCol) ?: "audio.mp3")
                    val nameLower = fileName.lowercase()
                    val dataPath = if (dataCol >= 0) (cursor.getString(dataCol) ?: "") else ""
                    val relPath = if (relCol >= 0) (cursor.getString(relCol) ?: "") else ""
                    val fullPathLower = "$relPath/$dataPath".replace('\\', '/').lowercase()
                    val mimeLower = if (mimeCol >= 0) (cursor.getString(mimeCol) ?: "").lowercase() else ""
                    val isMusic = if (isMusicCol >= 0) cursor.getInt(isMusicCol) else 1

                    val isMessengerOrVoice =
                        fullPathLower.contains("whatsapp") ||
                        fullPathLower.contains("viber") ||
                        fullPathLower.contains("voice note") ||
                        fullPathLower.contains("voice_note") ||
                        fullPathLower.contains("voicenote") ||
                        fullPathLower.contains("voicemail") ||
                        fullPathLower.contains("sound_recorder") ||
                        fullPathLower.contains("soundrecorder") ||
                        fullPathLower.contains("voice_recorder") ||
                        fullPathLower.contains("voicerecorder") ||
                        fullPathLower.contains("/recordings/") ||
                        fullPathLower.contains("/call/") ||
                        fullPathLower.contains("/calls/") ||
                        fullPathLower.contains("/callrecordings/") ||
                        fullPathLower.contains("/call_recordings/") ||
                        fullPathLower.contains("/ringtones/") ||
                        fullPathLower.contains("/notifications/") ||
                        fullPathLower.contains("/alarms/") ||
                        nameLower.startsWith("ptt-") ||
                        Regex("^aud-\\d+-wa\\d+").containsMatchIn(nameLower) ||
                        Regex("^audio_\\d{4}-\\d{2}-\\d{2}").containsMatchIn(nameLower) ||
                        Regex("^(call|record|rec)[-_ ]\\d+").containsMatchIn(nameLower) ||
                        nameLower.endsWith(".opus") ||
                        nameLower.endsWith(".amr") ||
                        nameLower.endsWith(".3gp") ||
                        nameLower.endsWith(".awb") ||
                        mimeLower.contains("opus") ||
                        mimeLower.contains("amr") ||
                        mimeLower.contains("3gpp") ||
                        (isMusic == 0 && (nameLower.endsWith(".ogg") || nameLower.endsWith(".oga") || mimeLower.contains("ogg")))

                    if (isMessengerOrVoice) {
                        excluded.put("ms_$id")
                        continue
                    }

                    val contentUri = Uri.withAppendedPath(MediaStore.Audio.Media.EXTERNAL_CONTENT_URI, id.toString())
                    val rawTitle = cursor.getString(titleCol) ?: ""
                    val rawArtist = cursor.getString(artistCol) ?: ""
                    val rawAlbum = cursor.getString(albumCol) ?: ""
                    val folderPath = relPath.ifBlank { File(dataPath).parent ?: "" }.replace('\\', '/').trimEnd('/')
                    val item = JSONObject().apply {
                        put("id", "ms_$id")
                        put("title", if (rawTitle.equals("<unknown>", true)) "" else rawTitle)
                        put("artist", if (rawArtist.equals("<unknown>", true)) "" else rawArtist)
                        put("album", if (rawAlbum.equals("<unknown>", true)) "" else rawAlbum)
                        put("duration", (cursor.getLong(durCol) / 1000L).toInt())
                        put("name", fileName)
                        put("folder", folderPath)
                        put("uri", contentUri.toString())
                    }
                    out.put(item)
                }
            }
            return JSONObject().apply {
                put("permission_needed", false)
                put("items", out)
                put("excluded_ids", excluded)
            }.toString()
        }

        @JavascriptInterface
        fun openExternalUrl(url: String) {
            try {
                startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
            } catch (_: Exception) {}
        }

        @JavascriptInterface
        fun deleteDeviceAudio(uriStr: String): Boolean {
            if (uriStr.isBlank()) return false
            return try {
                val uri = Uri.parse(uriStr)
                if (uriStr.startsWith("file://")) {
                    val f = File(uri.path ?: return false)
                    return if (f.exists()) f.delete() else false
                }
                if (uriStr.startsWith("content://")) {
                    try {
                        val rows = contentResolver.delete(uri, null, null)
                        if (rows > 0) return true
                    } catch (sec: SecurityException) {
                        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                            val pi = MediaStore.createDeleteRequest(contentResolver, listOf(uri))
                            runOnUiThread {
                                deleteLauncher.launch(IntentSenderRequest.Builder(pi.intentSender).build())
                            }
                            return true
                        }
                    }
                }
                false
            } catch (_: Exception) {
                false
            }
        }

        @JavascriptInterface
        fun shareAudioWithMetadata(uriStr: String, title: String, artist: String, album: String, coverUrl: String): Boolean {
            return try {
                val shareDir = File(cacheDir, "shared").apply {
                    mkdirs()
                    listFiles()?.forEach { it.delete() }
                }
                val safeName = "${artist.ifBlank { "Audio" }} - ${title.ifBlank { "Song" }}"
                    .replace(Regex("""[\\/:*?"<>|]"""), "_").trim()
                val rawBytes = if (uriStr.startsWith("content://")) {
                    contentResolver.openInputStream(Uri.parse(uriStr))?.use { it.readBytes() }
                } else {
                    val f = File(uriStr.removePrefix("file://"))
                    if (f.isFile) f.readBytes() else null
                } ?: return false

                // Determine extension
                val isMp3 = (rawBytes.size >= 3 && rawBytes[0] == 'I'.code.toByte() && rawBytes[1] == 'D'.code.toByte() && rawBytes[2] == '3'.code.toByte()) ||
                    (rawBytes.size >= 2 && rawBytes[0] == 0xFF.toByte() && (rawBytes[1].toInt() and 0xE0) == 0xE0)
                val ext = if (isMp3) "mp3" else "m4a"
                val outFile = File(shareDir, "$safeName.$ext")

                if (isMp3) {
                    val audioBody = stripId3v2(rawBytes)
                    val coverBytes = fetchCoverBytes(coverUrl)
                    val tagHeader = buildId3v23(title, artist, album, coverBytes)
                    outFile.outputStream().use { os ->
                        os.write(tagHeader)
                        os.write(audioBody)
                    }
                } else {
                    outFile.writeBytes(rawBytes)
                }

                val shareUri = FileProvider.getUriForFile(this@MainActivity, "${packageName}.fileprovider", outFile)
                val intent = Intent(Intent.ACTION_SEND).apply {
                    type = "audio/*"
                    putExtra(Intent.EXTRA_STREAM, shareUri)
                    addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                }
                runOnUiThread {
                    startActivity(Intent.createChooser(intent, "Отправить песню"))
                }
                true
            } catch (_: Exception) {
                false
            }
        }

        @JavascriptInterface
        fun downloadAndInstallApk(apkUrl: String): Boolean {
            Thread {
                val urls = listOf(
                    apkUrl.ifBlank { "https://86noname2434-ctrl.github.io/sona/Sona.apk" },
                    "https://86noname2434-ctrl.github.io/sona/Sona.apk",
                    "https://sona-music-player.netlify.app/Sona.apk"
                ).distinct()
                var downloaded: File? = null
                val outDir = File(cacheDir, "shared").apply { mkdirs() }
                val outFile = File(outDir, "Sona-update.apk")
                for (u in urls) {
                    try {
                        val conn = (URL(u).openConnection() as HttpURLConnection).apply {
                            instanceFollowRedirects = true
                            connectTimeout = 15000
                            readTimeout = 60000
                            setRequestProperty("User-Agent", "SonaAndroid/1.6")
                        }
                        if (conn.responseCode in 200..299) {
                            conn.inputStream.use { inp ->
                                outFile.outputStream().use { out -> inp.copyTo(out) }
                            }
                            if (outFile.length() > 500_000) {
                                downloaded = outFile
                                break
                            }
                        }
                    } catch (_: Exception) {}
                }
                runOnUiThread {
                    if (downloaded != null) {
                        try {
                            val apkUri = FileProvider.getUriForFile(this@MainActivity, "${packageName}.fileprovider", downloaded)
                            val installIntent = Intent(Intent.ACTION_VIEW).apply {
                                setDataAndType(apkUri, "application/vnd.android.package-archive")
                                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
                            }
                            startActivity(installIntent)
                        } catch (e: Exception) {
                            android.widget.Toast.makeText(this@MainActivity, "Ошибка установки: ${e.message}", android.widget.Toast.LENGTH_LONG).show()
                        }
                    } else {
                        android.widget.Toast.makeText(this@MainActivity, "Не удалось скачать обновление", android.widget.Toast.LENGTH_LONG).show()
                    }
                }
            }.start()
            return true
        }
    }

    private fun fetchCoverBytes(coverUrl: String): ByteArray? {
        if (coverUrl.isBlank()) return null
        return try {
            if (coverUrl.startsWith("data:image")) {
                val b64 = coverUrl.substringAfter("base64,", "")
                if (b64.isNotBlank()) Base64.decode(b64, Base64.DEFAULT) else null
            } else if (coverUrl.startsWith("http")) {
                val conn = (URL(coverUrl).openConnection() as HttpURLConnection).apply {
                    connectTimeout = 5000
                    readTimeout = 6000
                    instanceFollowRedirects = true
                }
                if (conn.responseCode in 200..299) conn.inputStream.use { it.readBytes() } else null
            } else null
        } catch (_: Exception) {
            null
        }
    }

    private fun stripId3v2(data: ByteArray): ByteArray {
        if (data.size < 10 || data[0] != 'I'.code.toByte() || data[1] != 'D'.code.toByte() || data[2] != '3'.code.toByte()) {
            return data
        }
        val size = ((data[6].toInt() and 0x7F) shl 21) or
            ((data[7].toInt() and 0x7F) shl 14) or
            ((data[8].toInt() and 0x7F) shl 7) or
            (data[9].toInt() and 0x7F)
        val offset = (10 + size).coerceAtMost(data.size)
        return data.copyOfRange(offset, data.size)
    }

    private fun buildId3v23(title: String, artist: String, album: String, cover: ByteArray?): ByteArray {
        val frames = ByteArrayOutputStream()
        fun addTextFrame(id: String, text: String) {
            if (text.isBlank()) return
            val strBytes = text.toByteArray(Charsets.UTF_16)
            val payloadSize = 1 + strBytes.size
            frames.write(id.toByteArray(Charsets.US_ASCII))
            frames.write(byteArrayOf(((payloadSize shr 24) and 0xFF).toByte(), ((payloadSize shr 16) and 0xFF).toByte(), ((payloadSize shr 8) and 0xFF).toByte(), (payloadSize and 0xFF).toByte()))
            frames.write(byteArrayOf(0, 0))
            frames.write(1) // UTF-16 with BOM
            frames.write(strBytes)
        }
        addTextFrame("TIT2", title)
        if (artist.isNotBlank() && artist != "Неизвестный исполнитель") addTextFrame("TPE1", artist)
        if (album.isNotBlank()) addTextFrame("TALB", album)
        if (cover != null && cover.size > 200) {
            val mime = "image/jpeg".toByteArray(Charsets.US_ASCII)
            val payloadSize = 1 + mime.size + 1 + 1 + 1 + cover.size
            frames.write("APIC".toByteArray(Charsets.US_ASCII))
            frames.write(byteArrayOf(((payloadSize shr 24) and 0xFF).toByte(), ((payloadSize shr 16) and 0xFF).toByte(), ((payloadSize shr 8) and 0xFF).toByte(), (payloadSize and 0xFF).toByte()))
            frames.write(byteArrayOf(0, 0))
            frames.write(0) // encoding
            frames.write(mime)
            frames.write(0)
            frames.write(3) // front cover
            frames.write(0) // empty desc
            frames.write(cover)
        }
        val frameBytes = frames.toByteArray()
        val sz = frameBytes.size
        val header = byteArrayOf(
            'I'.code.toByte(), 'D'.code.toByte(), '3'.code.toByte(), 3, 0, 0,
            ((sz shr 21) and 0x7F).toByte(),
            ((sz shr 14) and 0x7F).toByte(),
            ((sz shr 7) and 0x7F).toByte(),
            (sz and 0x7F).toByte()
        )
        return header + frameBytes
    }

    @SuppressLint("SetJavaScriptEnabled")
    @Suppress("DEPRECATION")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.statusBarColor = Color.parseColor("#080610")
        window.navigationBarColor = Color.parseColor("#080610")

        webView = WebView(this)
        setContentView(webView)

        webView.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            databaseEnabled = true
            mediaPlaybackRequiresUserGesture = false
            cacheMode = WebSettings.LOAD_DEFAULT
            allowFileAccess = true
            allowContentAccess = true
            allowFileAccessFromFileURLs = true
            allowUniversalAccessFromFileURLs = true
        }

        webView.addJavascriptInterface(SonaBridge(), "SonaAndroid")
        webView.webViewClient = WebViewClient()
        webView.webChromeClient = object : WebChromeClient() {
            override fun onShowFileChooser(
                webView: WebView?,
                callback: ValueCallback<Array<Uri>>?,
                params: FileChooserParams?
            ): Boolean {
                filePathCallback?.onReceiveValue(null)
                filePathCallback = callback
                val intent = params?.createIntent() ?: Intent(Intent.ACTION_GET_CONTENT).apply {
                    type = "audio/*"
                    putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true)
                }
                filePickerLauncher.launch(intent)
                return true
            }
        }

        val perm = if (Build.VERSION.SDK_INT >= 33) {
            Manifest.permission.READ_MEDIA_AUDIO
        } else {
            Manifest.permission.READ_EXTERNAL_STORAGE
        }
        if (ContextCompat.checkSelfPermission(this, perm) != PackageManager.PERMISSION_GRANTED) {
            permLauncher.launch(perm)
        }

        webView.loadUrl("file:///android_asset/www/index.html")
    }

    override fun onConfigurationChanged(newConfig: android.content.res.Configuration) {
        super.onConfigurationChanged(newConfig)
        webView.post { webView.requestLayout() }
    }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        if (webView.canGoBack()) webView.goBack() else super.onBackPressed()
    }
}
