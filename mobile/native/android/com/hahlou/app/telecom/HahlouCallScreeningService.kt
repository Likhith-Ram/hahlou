package com.hahlou.app.telecom

import android.content.Context
import android.os.Build
import android.telecom.Call
import android.telecom.CallScreeningService
import androidx.annotation.RequiresApi
import org.json.JSONArray

/**
 * Pre-ring cellular call screening service (Android 10+ / API 29+).
 *
 * Evaluates incoming caller handles against the local Hahlou directory cache
 * inside Android's 5-second CallScreeningService SLA and forwards incoming
 * call signals to the React Native bridge when available.
 */
@RequiresApi(Build.VERSION_CODES.Q)
class HahlouCallScreeningService : CallScreeningService() {

  override fun onScreenCall(callDetails: Call.Details) {
    val rawHandle = callDetails.handle?.schemeSpecificPart.orEmpty()
    val normalized = normalizeE164(rawHandle)
    val verificationStatus = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
      callDetails.callerNumberVerificationStatus
    } else {
      0
    }

    val match = lookupLocalEntry(normalized)
    val responseBuilder = CallResponse.Builder()
    var decision = "unknown"
    var label: String? = null

    if (match != null) {
      label = match.second
      if (match.first == "block") {
        decision = "blocked"
        responseBuilder
          .setDisallowCall(true)
          .setRejectCall(true)
          .setSkipCallLog(false)
          .setSkipNotification(true)
      } else {
        decision = "allowed"
      }
    }

    HahlouTelecomModule.emitIncomingCall(
      phoneE164 = normalized,
      decision = decision,
      label = label,
      verificationStatus = verificationStatus,
    )

    respondToCall(callDetails, responseBuilder.build())
  }

  private fun lookupLocalEntry(phoneE164: String): Pair<String, String>? {
    if (phoneE164.isBlank()) return null
    val prefs = applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
    val rawJson = prefs.getString(KEY_DIRECTORY_JSON, null) ?: return null
    return try {
      val arr = JSONArray(rawJson)
      for (i in 0 until arr.length()) {
        val obj = arr.optJSONObject(i) ?: continue
        val entryPhone = obj.optString("phoneE164", "")
        if (entryPhone == phoneE164) {
          val action = obj.optString("action", "allow")
          val label = obj.optString("label", "")
          return Pair(action, label)
        }
      }
      null
    } catch (_: Exception) {
      null
    }
  }

  companion object {
    const val PREFS_NAME = "hahlou_call_directory"
    const val KEY_DIRECTORY_JSON = "entries_json"

    fun normalizeE164(raw: String): String {
      val stripped = raw.replace(Regex("[^\\d+]"), "")
      if (stripped.isEmpty()) return ""
      if (stripped.startsWith("00") && stripped.length > 4) {
        return "+${stripped.substring(2)}"
      }
      if (stripped.startsWith("+")) return stripped
      val digits = stripped.filter { it.isDigit() }
      return when {
        digits.length == 10 && digits[0] in '6'..'9' -> "+91$digits"
        digits.length == 11 && digits.startsWith("0") && digits[1] in '6'..'9' -> "+91${digits.substring(1)}"
        digits.length == 12 && digits.startsWith("91") -> "+$digits"
        else -> "+$digits"
      }
    }
  }
}
