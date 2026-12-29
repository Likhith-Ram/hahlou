package com.hahlou.app.telecom

import android.telecom.Call
import android.telecom.InCallService
import java.lang.ref.WeakReference

/**
 * Default dialer InCallService (Phase 2) for managing active cellular calls
 * and triggering Carrier Conditional Call Forwarding handoff ("Screen with Hahlou AI").
 */
class HahlouInCallService : InCallService() {

  private val callback = object : Call.Callback() {
    override fun onStateChanged(call: Call, state: Int) {
      if (state == Call.STATE_DISCONNECTED) {
        clearCallRef(call)
      }
    }
  }

  override fun onCallAdded(call: Call) {
    super.onCallAdded(call)
    currentCallRef = WeakReference(call)
    call.registerCallback(callback)
    val handle = call.details?.handle?.schemeSpecificPart.orEmpty()
    if (handle.isNotEmpty()) {
      HahlouTelecomModule.emitIncomingCall(
        phoneE164 = HahlouCallScreeningService.normalizeE164(handle),
        decision = "unknown",
        label = null,
        verificationStatus = null,
      )
    }
  }

  override fun onCallRemoved(call: Call) {
    call.unregisterCallback(callback)
    clearCallRef(call)
    super.onCallRemoved(call)
  }

  private fun clearCallRef(call: Call) {
    if (currentCallRef?.get() === call) {
      currentCallRef = null
    }
  }

  companion object {
    @Volatile
    private var currentCallRef: WeakReference<Call>? = null

    fun rejectForScreening(): Boolean {
      val call = currentCallRef?.get() ?: return false
      call.reject(false, null)
      return true
    }

    fun answerActiveCall(): Boolean {
      val call = currentCallRef?.get() ?: return false
      call.answer(0)
      return true
    }

    fun hangupActiveCall(): Boolean {
      val call = currentCallRef?.get() ?: return false
      call.disconnect()
      return true
    }
  }
}
