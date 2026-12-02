package uk.co.jmuk.beni.pocket

import android.content.Context
import android.content.Intent
import android.media.AudioFormat
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.util.Log
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileInputStream
import java.util.Locale
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * Beni's voice and ears in away mode, from the phone's own speech engines (the home gateway uses Kokoro and
 * Whisper on the home AI server, which isn't reachable away from home). Called from Python
 * (android/app/src/main/python/pocket_voice.py, through Chaquopy) on the gateway's worker threads: every
 * method blocks until it's done, and anything Android needs on the main thread is posted there.
 *
 *  - [synthesize]: text -> a WAV file, with the phone's text-to-speech (Beni's speaker plays it).
 *  - [transcribe]: 16 kHz mono PCM (Beni's microphone, or the phone's push-to-talk) -> text. Android 13+ lets a
 *    recognizer read audio from a pipe; the on-device recognizer is tried first, then the default (online) one.
 */
object PocketSpeech {
    private const val TAG = "BeniPocket"
    /** How much faster than real time audio is fed to the recognizer. Google's on-device one reads a pipe as
     *  fast as it can and then hears nothing; paced, it works. 4x: a 3 s sentence word-perfect in ~1 s on the
     *  OnePlus 9 Pro (live 2026-11-23; its final result is empty, the text comes in the partial results). */
    @JvmStatic var feedSpeed = 4.0f
    private const val CHUNK = 640                                 // 20 ms at 16 kHz mono s16
    private val main = Handler(Looper.getMainLooper())
    private lateinit var app: Context
    @Volatile private var tts: TextToSpeech? = null
    private val ttsInit = CountDownLatch(1)
    @Volatile private var ttsOk = false
    private val ttsLock = Any()

    fun init(context: Context) {
        app = context.applicationContext
        main.post {
            tts = TextToSpeech(app) { status ->
                ttsOk = status == TextToSpeech.SUCCESS
                ttsInit.countDown()
            }
        }
    }

    fun shutdown() = main.post { tts?.shutdown(); tts = null }

    private fun readyTts(): TextToSpeech? {
        ttsInit.await(10, TimeUnit.SECONDS)
        return tts?.takeIf { ttsOk }
    }

    /** The phone's installed English voices, best first: [{name, locale, quality}] as JSON. */
    @JvmStatic
    fun voices(): String {
        val t = readyTts() ?: return "[]"
        val out = JSONArray()
        runCatching { t.voices }.getOrNull().orEmpty()
            .filter { it.locale.language == "en" && !it.isNetworkConnectionRequired &&
                it.features?.contains(TextToSpeech.Engine.KEY_FEATURE_NOT_INSTALLED) != true }
            .sortedWith(compareBy({ it.locale.toLanguageTag() }, { -it.quality }, { it.name }))
            .forEach { out.put(JSONObject().put("name", it.name).put("locale", it.locale.toLanguageTag()).put("quality", it.quality)) }
        return out.toString()
    }

    /** Speak [text] into a WAV file at [outPath]. Returns "" when done, else what went wrong. */
    @JvmStatic
    fun synthesize(text: String, voiceName: String?, rate: Float, outPath: String): String {
        val t = readyTts() ?: return "this phone's text-to-speech isn't available"
        synchronized(ttsLock) {                                   // one utterance at a time: one listener
            val id = UUID.randomUUID().toString()
            val done = CountDownLatch(1)
            var err = ""
            t.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                override fun onStart(utteranceId: String?) {}
                override fun onDone(utteranceId: String?) { if (utteranceId == id) done.countDown() }
                @Deprecated("Deprecated in Java")
                override fun onError(utteranceId: String?) { if (utteranceId == id) { err = "text-to-speech failed"; done.countDown() } }
                override fun onError(utteranceId: String?, errorCode: Int) {
                    if (utteranceId == id) { err = "text-to-speech failed ($errorCode)"; done.countDown() }
                }
            })
            voiceName?.let { n -> runCatching { t.voices }.getOrNull()?.firstOrNull { it.name == n }?.let { t.voice = it } }
            t.setSpeechRate(rate.coerceIn(0.5f, 2.0f))
            if (t.synthesizeToFile(text, Bundle(), File(outPath), id) != TextToSpeech.SUCCESS) return "text-to-speech failed"
            if (!done.await(30, TimeUnit.SECONDS)) return "text-to-speech took too long"
            return err
        }
    }

    /** Recognise the speech in [pcmPath] (16 kHz mono s16le). JSON {"text"} (empty: nothing said) or {"error"}. */
    @JvmStatic
    fun transcribe(pcmPath: String, language: String?): String {
        if (Build.VERSION.SDK_INT < 33) return JSONObject().put("error", "speech recognition from Beni's microphone needs Android 13 or newer").toString()
        val lang = language ?: Locale.getDefault().takeIf { it.language == "en" }?.toLanguageTag() ?: "en-GB"
        val first = recognise(pcmPath, lang, onDevice = true)
        if (!first.has("error") && first.optString("text").isNotBlank()) return first.toString()
        // Nothing heard on the device (or it can't take audio from a pipe): ask the default recognizer.
        Log.i(TAG, "on-device recognition: ${first.optString("error").ifEmpty { "heard nothing" }}; trying the default recognizer")
        val second = recognise(pcmPath, lang, onDevice = false)
        return (if (second.has("error") && !first.has("error")) first else second).toString()
    }

    private fun recognise(pcmPath: String, lang: String, onDevice: Boolean): JSONObject {
        val out = JSONObject()
        val done = CountDownLatch(1)
        var rec: SpeechRecognizer? = null
        var pipe: Array<ParcelFileDescriptor>? = null
        var partial = ""                                       // Google's on-device recognizer can end with an empty final
        main.post {
            try {
                val available = if (onDevice) Build.VERSION.SDK_INT >= 31 && SpeechRecognizer.isOnDeviceRecognitionAvailable(app)
                                else SpeechRecognizer.isRecognitionAvailable(app)
                if (!available) { out.put("error", if (onDevice) "no on-device recognizer" else "no speech recognizer on this phone"); done.countDown(); return@post }
                val r = if (onDevice) SpeechRecognizer.createOnDeviceSpeechRecognizer(app) else SpeechRecognizer.createSpeechRecognizer(app)
                rec = r
                val p = ParcelFileDescriptor.createPipe()
                pipe = p
                r.setRecognitionListener(object : RecognitionListener {
                    override fun onResults(results: Bundle) {
                        val all = results.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                        Log.d(TAG, "stt final: keys=${results.keySet().toList()} lens=${all?.map { it.length }} partial=${partial.length}")
                        out.put("text", all?.firstOrNull { it.isNotBlank() } ?: partial)
                        Log.d(TAG, "stt ${if (onDevice) "on-device" else "default"}: ${out.optString("text").length} chars")
                        results.getFloatArray(SpeechRecognizer.CONFIDENCE_SCORES)?.firstOrNull()?.let { out.put("confidence", it.toDouble()) }
                        done.countDown()
                    }
                    override fun onError(error: Int) {
                        Log.d(TAG, "stt ${if (onDevice) "on-device" else "default"}: error $error, partial=${partial.length}")
                        if (partial.isNotBlank()) out.put("text", partial)
                        else if (error == SpeechRecognizer.ERROR_NO_MATCH || error == SpeechRecognizer.ERROR_SPEECH_TIMEOUT) out.put("text", "")
                        else out.put("error", "speech recognition error $error")
                        done.countDown()
                    }
                    override fun onReadyForSpeech(params: Bundle?) {}
                    override fun onBeginningOfSpeech() {}
                    override fun onRmsChanged(rmsdB: Float) {}
                    override fun onBufferReceived(buffer: ByteArray?) {}
                    override fun onEndOfSpeech() {}
                    override fun onPartialResults(partialResults: Bundle?) {
                        partialResults?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull { it.isNotBlank() }?.let { partial = it }
                    }
                    override fun onEvent(eventType: Int, params: Bundle?) {}
                })
                r.startListening(Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                    .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                    .putExtra(RecognizerIntent.EXTRA_LANGUAGE, lang)
                    .putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
                    .putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
                    .putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE, p[0])
                    .putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_CHANNEL_COUNT, 1)
                    .putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_ENCODING, AudioFormat.ENCODING_PCM_16BIT)
                    .putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_SAMPLING_RATE, 16000))
                Thread({
                    runCatching {
                        FileInputStream(pcmPath).use { i ->
                            ParcelFileDescriptor.AutoCloseOutputStream(p[1]).use { o ->
                                val buf = ByteArray(CHUNK)
                                val t0 = System.nanoTime()
                                var sent = 0L
                                while (true) {
                                    val n = i.read(buf)
                                    if (n <= 0) break
                                    o.write(buf, 0, n)
                                    sent += n
                                    // pace: `sent` bytes are sent/32 ms of audio
                                    val due = (sent / 32.0 / feedSpeed * 1e6).toLong() - (System.nanoTime() - t0)
                                    if (due > 0) Thread.sleep(due / 1_000_000, (due % 1_000_000).toInt())
                                }
                            }
                        }
                    }.onFailure { Log.w(TAG, "stt feed: ${it.message}") }
                }, "pocket-stt-feed").start()
            } catch (e: Exception) {
                out.put("error", e.message ?: e.toString())
                done.countDown()
            }
        }
        if (!done.await(60, TimeUnit.SECONDS)) out.put("error", "speech recognition took too long")
        main.post {
            runCatching { rec?.destroy() }
            runCatching { pipe?.get(0)?.close() }
        }
        return out
    }
}
