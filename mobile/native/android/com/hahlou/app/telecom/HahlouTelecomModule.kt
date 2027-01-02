package com.hahlou.app.telecom

import android.Manifest
import android.app.Activity
import android.app.role.RoleManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.net.Uri
import android.os.Build
import android.telecom.TelecomManager
import android.util.Base64
import androidx.core.content.ContextCompat
import com.facebook.react.bridge.ActivityEventListener
import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.BaseActivityEventListener
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.bridge.ReadableArray
import com.facebook.react.modules.core.DeviceEventManagerModule
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicBoolean

class HahlouTelecomModule(
  private val reactCtx: ReactApplicationContext,
) : ReactContextBaseJavaModule(reactCtx) {

  private var pendingRolePromise: Promise? = null
  private var pendingRoleRequestCode: Int = -1
  private val isStreaming = AtomicBoolean(false)
  private var audioRecord: AudioRecord? = null
  private var recordThread: Thread? = null

  private val activityListener: ActivityEventListener = object : BaseActivityEventListener() {
    override fun onActivityResult(
      activity: Activity,
      requestCode: Int,
      resultCode: Int,
      data: Intent?,
    ) {
      if (requestCode == pendingRoleRequestCode && pendingRolePromise != null) {
        val granted = resultCode == Activity.RESULT_OK
        pendingRolePromise?.resolve(granted)
        pendingRolePromise = null
        pendingRoleRequestCode = -1
      }
    }
  }

  init {
    instance = this
    reactCtx.addActivityEventListener(activityListener)
  }

  override fun getName(): String = "HahlouTelecom"

  @ReactMethod
  fun addListener(eventName: String) {
    // Required for NativeEventEmitter
  }

  @ReactMethod
  fun removeListeners(count: Int) {
    // Required for NativeEventEmitter
  }

  @ReactMethod
  fun getRoleStatus(promise: Promise) {
    val map = Arguments.createMap()
    val telecom = reactCtx.getSystemService(Context.TELECOM_SERVICE) as? TelecomManager
    val pkg = reactCtx.packageName
    val defaultDialerHeld = telecom?.defaultDialerPackage == pkg
    var callScreeningHeld = false
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
      val rm = reactCtx.getSystemService(Context.ROLE_SERVICE) as? RoleManager
      callScreeningHeld = rm?.isRoleHeld(RoleManager.ROLE_CALL_SCREENING) == true
    }
    map.putBoolean("callScreeningHeld", callScreeningHeld)
    map.putBoolean("defaultDialerHeld", defaultDialerHeld)
    map.putBoolean("callDirectoryEnabled", false)
    map.putString(
      "note",
      if (callScreeningHeld) "Hahlou Call Screening role active." else "Call Screening role not yet granted.",
    )
    promise.resolve(map)
  }

  @ReactMethod
  fun requestCallScreeningRole(promise: Promise) {
    if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) {
      promise.resolve(false)
      return
    }
    val activity = reactCtx.currentActivity
    if (activity == null) {
      promise.resolve(false)
      return
    }
    val rm = reactCtx.getSystemService(Context.ROLE_SERVICE) as? RoleManager
    if (rm == null || !rm.isRoleAvailable(RoleManager.ROLE_CALL_SCREENING)) {
      promise.resolve(false)
      return
    }
    if (rm.isRoleHeld(RoleManager.ROLE_CALL_SCREENING)) {
      promise.resolve(true)
      return
    }
    pendingRolePromise = promise
    pendingRoleRequestCode = REQ_CALL_SCREENING_ROLE
    activity.startActivityForResult(
      rm.createRequestRoleIntent(RoleManager.ROLE_CALL_SCREENING),
      REQ_CALL_SCREENING_ROLE,
    )
  }

  @ReactMethod
  fun requestDialerRole(promise: Promise) {
    val activity = reactCtx.currentActivity
    if (activity == null) {
      promise.resolve(false)
      return
    }
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
      val rm = reactCtx.getSystemService(Context.ROLE_SERVICE) as? RoleManager
      if (rm != null && rm.isRoleAvailable(RoleManager.ROLE_DIALER)) {
        if (rm.isRoleHeld(RoleManager.ROLE_DIALER)) {
          promise.resolve(true)
          return
        }
        pendingRolePromise = promise
        pendingRoleRequestCode = REQ_DIALER_ROLE
        activity.startActivityForResult(
          rm.createRequestRoleIntent(RoleManager.ROLE_DIALER),
          REQ_DIALER_ROLE,
        )
        return
      }
    }
    val intent = Intent(TelecomManager.ACTION_CHANGE_DEFAULT_DIALER)
      .putExtra(TelecomManager.EXTRA_CHANGE_DEFAULT_DIALER_PACKAGE_NAME, reactCtx.packageName)
    pendingRolePromise = promise
    pendingRoleRequestCode = REQ_DIALER_ROLE
    activity.startActivityForResult(intent, REQ_DIALER_ROLE)
  }

  @ReactMethod
  fun syncCallDirectory(entries: ReadableArray, promise: Promise) {
    try {
      val jsonArr = JSONArray()
      for (i in 0 until entries.size()) {
        val item = entries.getMap(i) ?: continue
        val obj = JSONObject()
        obj.put("phoneE164", item.getString("phoneE164") ?: "")
        obj.put("label", item.getString("label") ?: "")
        obj.put("action", item.getString("action") ?: "allow")
        jsonArr.put(obj)
      }
      val prefs = reactCtx.getSharedPreferences(
        HahlouCallScreeningService.PREFS_NAME,
        Context.MODE_PRIVATE,
      )
      prefs.edit()
        .putString(HahlouCallScreeningService.KEY_DIRECTORY_JSON, jsonArr.toString())
        .apply()

      val res = Arguments.createMap()
      res.putInt("synced", jsonArr.length())
      res.putBoolean("nativeApplied", true)
      promise.resolve(res)
    } catch (e: Exception) {
      promise.reject("SYNC_ERROR", e.message, e)
    }
  }

  @ReactMethod
  fun startPcmStream(promise: Promise) {
    if (ContextCompat.checkSelfPermission(reactCtx, Manifest.permission.RECORD_AUDIO)
      != PackageManager.PERMISSION_GRANTED
    ) {
      promise.reject("PERMISSION_DENIED", "RECORD_AUDIO permission not granted.")
      return
    }
    if (isStreaming.get()) {
      promise.resolve(true)
      return
    }

    val sampleRate = 16000
    val minBuf = AudioRecord.getMinBufferSize(
      sampleRate,
      AudioFormat.CHANNEL_IN_MONO,
      AudioFormat.ENCODING_PCM_16BIT,
    )
    if (minBuf <= 0) {
      promise.reject("AUDIO_INIT_ERROR", "Unable to determine AudioRecord buffer size.")
      return
    }
    val bufferSize = maxOf(minBuf * 2, 8192)
    val recorder = AudioRecord(
      MediaRecorder.AudioSource.VOICE_COMMUNICATION,
      sampleRate,
      AudioFormat.CHANNEL_IN_MONO,
      AudioFormat.ENCODING_PCM_16BIT,
      bufferSize,
    )
    if (recorder.state != AudioRecord.STATE_INITIALIZED) {
      recorder.release()
      promise.reject("AUDIO_INIT_ERROR", "Failed to initialize 16 kHz AudioRecord.")
      return
    }

    audioRecord = recorder
    isStreaming.set(true)
    recorder.startRecording()

    recordThread = Thread {
      val chunkBytes = ByteArray(4096)
      while (isStreaming.get()) {
        val read = recorder.read(chunkBytes, 0, chunkBytes.size)
        if (read > 0) {
          val b64 = Base64.encodeToString(chunkBytes, 0, read, Base64.NO_WRAP)
          val payload = Arguments.createMap()
          payload.putString("pcmBase64", b64)
          payload.putInt("sampleRate", sampleRate)
          emitEvent("HahlouPcmChunk", payload)
        }
      }
    }.also { it.start() }

    promise.resolve(true)
  }

  @ReactMethod
  fun stopPcmStream(promise: Promise) {
    isStreaming.set(false)
    try {
      audioRecord?.stop()
    } catch (_: Exception) {
    }
    try {
      audioRecord?.release()
    } catch (_: Exception) {
    }
    audioRecord = null
    recordThread = null
    promise.resolve(null)
  }

  @ReactMethod
  fun dialMmiCode(code: String, promise: Promise) {
    val clean = code.trim()
    if (clean.isEmpty()) {
      promise.resolve(false)
      return
    }
    try {
      val uri = Uri.fromParts("tel", clean, null)
      val intent = Intent(Intent.ACTION_DIAL, uri).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
      reactCtx.startActivity(intent)
      promise.resolve(true)
    } catch (e: Exception) {
      promise.reject("DIAL_ERROR", e.message, e)
    }
  }

  private fun emitEvent(name: String, params: Any) {
    if (!reactCtx.hasActiveReactInstance()) return
    reactCtx
      .getJSModule(DeviceEventManagerModule.RCTDeviceEventEmitter::class.java)
      .emit(name, params)
  }

  companion object {
    private const val REQ_CALL_SCREENING_ROLE = 4401
    private const val REQ_DIALER_ROLE = 4402

    @Volatile
    private var instance: HahlouTelecomModule? = null

    fun emitIncomingCall(
      phoneE164: String,
      decision: String,
      label: String?,
      verificationStatus: Int?,
    ) {
      val mod = instance ?: return
      val map = Arguments.createMap()
      map.putString("phoneE164", phoneE164)
      map.putString("decision", decision)
      if (label != null) map.putString("label", label)
      if (verificationStatus != null) map.putInt("verificationStatus", verificationStatus)
      mod.emitEvent("HahlouIncomingCall", map)
    }
  }
}
