package com.hahlou.app.telecom

import android.telecom.Connection
import android.telecom.ConnectionRequest
import android.telecom.ConnectionService
import android.telecom.DisconnectCause
import android.telecom.PhoneAccountHandle
import android.telecom.TelecomManager

/**
 * Self-managed ConnectionService for Track B Protected VoIP / Callback calls
 * bridged through Hahlou's cloud media server.
 */
class HahlouConnectionService : ConnectionService() {

  override fun onCreateOutgoingConnection(
    connectionManagerPhoneAccount: PhoneAccountHandle?,
    request: ConnectionRequest?,
  ): Connection {
    val conn = HahlouVoipConnection()
    conn.setConnectionProperties(Connection.PROPERTY_SELF_MANAGED)
    conn.setAudioModeIsVoip(true)
    request?.address?.let { conn.setAddress(it, TelecomManager.PRESENTATION_ALLOWED) }
    conn.setDialing()
    return conn
  }

  override fun onCreateIncomingConnection(
    connectionManagerPhoneAccount: PhoneAccountHandle?,
    request: ConnectionRequest?,
  ): Connection {
    val conn = HahlouVoipConnection()
    conn.setConnectionProperties(Connection.PROPERTY_SELF_MANAGED)
    conn.setAudioModeIsVoip(true)
    request?.address?.let { conn.setAddress(it, TelecomManager.PRESENTATION_ALLOWED) }
    conn.setRinging()
    return conn
  }

  private class HahlouVoipConnection : Connection() {
    override fun onAnswer() {
      setActive()
    }

    override fun onReject() {
      setDisconnected(DisconnectCause(DisconnectCause.REJECTED))
      destroy()
    }

    override fun onDisconnect() {
      setDisconnected(DisconnectCause(DisconnectCause.LOCAL))
      destroy()
    }

    override fun onHold() {
      setOnHold()
    }

    override fun onUnhold() {
      setActive()
    }
  }
}
