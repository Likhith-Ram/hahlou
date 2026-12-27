/**
 * hooks/useAudioStream.ts — Real-time microphone → WebSocket streaming hook.
 *
 * Key properties:
 * 1. Prefers AudioWorkletNode (off main thread via Blob URL) with fallback to
 *    ScriptProcessorNode when AudioWorklet is unavailable.
 * 2. Routes capture through a silent GainNode (gain = 0) → audioCtx.destination
 *    so Chromium/WebKit always pump audio frames without microphone feedback.
 * 3. Linearly resamples to 16 kHz mono float32 when browsers ignore the requested
 *    AudioContext sampleRate.
 * 4. Reconnects the WebSocket with exponential backoff (up to 5 retries) on
 *    transient drops while keeping the microphone capture alive. Never retries
 *    after intentional stopStream() or protocol/auth close codes.
 * 5. Authenticates via the first text message (raw API key) and reads all URLs
 *    from lib/config.
 */

import { useState, useRef, useCallback, useEffect } from "react";
import { WS_BASE, API_KEY } from "@/lib/config";

export type StreamResult = {
  window_index: number;
  prob_ai: number;
  verdict: string;
  risk_band: string;
  risk_css: string;
  status_level: string;
  status_confidence: number;
};

type WebkitWindow = typeof window & { webkitAudioContext?: typeof AudioContext };

const TARGET_SAMPLE_RATE = 16_000;
const CHUNK_SAMPLES = 4096;
const MAX_RECONNECT_ATTEMPTS = 5;
const NON_RETRYABLE_CLOSE_CODES = new Set([1000, 1011, 4003, 4008, 4009, 4010]);

const WORKLET_SOURCE = `
class HahlouCaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this._buffer = new Float32Array(${CHUNK_SAMPLES});
    this._offset = 0;
  }
  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (!channel) return true;
    let srcOffset = 0;
    while (srcOffset < channel.length) {
      const space = this._buffer.length - this._offset;
      const take = Math.min(space, channel.length - srcOffset);
      this._buffer.set(channel.subarray(srcOffset, srcOffset + take), this._offset);
      this._offset += take;
      srcOffset += take;
      if (this._offset >= this._buffer.length) {
        this.port.postMessage(this._buffer.slice(0));
        this._offset = 0;
      }
    }
    return true;
  }
}
registerProcessor("hahlou-capture-processor", HahlouCaptureProcessor);
`;

function toPcm16kBuffer(input: Float32Array, fromRate: number): ArrayBuffer {
  if (fromRate === TARGET_SAMPLE_RATE) {
    return input.slice().buffer;
  }
  const ratio = fromRate / TARGET_SAMPLE_RATE;
  const outLength = Math.max(1, Math.floor(input.length / ratio));
  const out = new Float32Array(outLength);
  for (let i = 0; i < outLength; i++) {
    const srcPos = i * ratio;
    const idx = Math.floor(srcPos);
    const frac = srcPos - idx;
    const a = input[idx] ?? 0;
    const b = input[Math.min(idx + 1, input.length - 1)] ?? a;
    out[i] = a + (b - a) * frac;
  }
  return out.buffer;
}

export function useAudioStream() {
  const [isStreaming, setIsStreaming] = useState(false);
  const [latestResult, setLatestResult] = useState<StreamResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const audioContextRef = useRef<AudioContext | null>(null);
  const mediaStreamRef = useRef<MediaStream | null>(null);
  const sourceRef = useRef<MediaStreamAudioSourceNode | null>(null);
  const workletNodeRef = useRef<AudioWorkletNode | null>(null);
  const workletUrlRef = useRef<string | null>(null);
  const scriptProcessorRef = useRef<ScriptProcessorNode | null>(null);
  const silentGainRef = useRef<GainNode | null>(null);
  const reconnectTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const reconnectAttemptsRef = useRef(0);

  const isStoppingRef = useRef(false);
  const isStartingRef = useRef(false);
  const stopStreamRef = useRef<() => void>(() => {});
  const openSocketRef = useRef<() => void>(() => {});

  const clearReconnectTimer = useCallback(() => {
    if (reconnectTimerRef.current) {
      clearTimeout(reconnectTimerRef.current);
      reconnectTimerRef.current = null;
    }
  }, []);

  const stopStream = useCallback(() => {
    isStoppingRef.current = true;
    clearReconnectTimer();
    reconnectAttemptsRef.current = 0;
    setIsStreaming(false);

    if (workletNodeRef.current) {
      workletNodeRef.current.port.onmessage = null;
      workletNodeRef.current.disconnect();
      workletNodeRef.current = null;
    }
    if (workletUrlRef.current) {
      URL.revokeObjectURL(workletUrlRef.current);
      workletUrlRef.current = null;
    }
    if (scriptProcessorRef.current) {
      scriptProcessorRef.current.disconnect();
      scriptProcessorRef.current.onaudioprocess = null;
      scriptProcessorRef.current = null;
    }
    if (silentGainRef.current) {
      silentGainRef.current.disconnect();
      silentGainRef.current = null;
    }
    if (sourceRef.current) {
      sourceRef.current.disconnect();
      sourceRef.current = null;
    }
    if (mediaStreamRef.current) {
      mediaStreamRef.current.getTracks().forEach((track) => track.stop());
      mediaStreamRef.current = null;
    }
    if (audioContextRef.current && audioContextRef.current.state !== "closed") {
      audioContextRef.current.close();
      audioContextRef.current = null;
    }
    if (wsRef.current) {
      const ws = wsRef.current;
      wsRef.current = null;
      ws.close(1000, "Client stopped stream");
    }

    isStoppingRef.current = false;
  }, [clearReconnectTimer]);

  const sendPcmChunk = useCallback((samples: Float32Array, sampleRate: number) => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(toPcm16kBuffer(samples, sampleRate));
    }
  }, []);

  const openSocket = useCallback(() => {
    if (isStoppingRef.current) return;
    clearReconnectTimer();

    const ws = new WebSocket(`${WS_BASE}/stream`);
    wsRef.current = ws;

    ws.onopen = () => {
      reconnectAttemptsRef.current = 0;
      setError(null);
      ws.send(API_KEY || "");
      setIsStreaming(true);
    };

    ws.onmessage = (event) => {
      try {
        const result: StreamResult = JSON.parse(event.data as string);
        setLatestResult(result);
      } catch (e) {
        console.error("Failed to parse WebSocket message", e);
      }
    };

    ws.onerror = () => {
      // Wait for onclose to decide whether to retry or stop.
    };

    ws.onclose = (event) => {
      if (wsRef.current === ws) {
        wsRef.current = null;
      }
      if (isStoppingRef.current) return;

      if (NON_RETRYABLE_CLOSE_CODES.has(event.code)) {
        if (event.code === 4003) {
          setError("Authentication failed. Check your NEXT_PUBLIC_API_KEY.");
        } else if (event.code === 4008) {
          setError("Stream authentication timed out.");
        } else if (event.code !== 1000) {
          setError(event.reason || "Stream closed by server.");
        }
        stopStreamRef.current();
        return;
      }

      if (reconnectAttemptsRef.current >= MAX_RECONNECT_ATTEMPTS) {
        setError("WebSocket connection lost. Ensure the backend is running.");
        stopStreamRef.current();
        return;
      }

      const attempt = reconnectAttemptsRef.current;
      reconnectAttemptsRef.current += 1;
      const delayMs = Math.min(1000 * 2 ** attempt, 16_000);
      setError(`Connection dropped. Reconnecting (${attempt + 1}/${MAX_RECONNECT_ATTEMPTS})...`);
      reconnectTimerRef.current = setTimeout(() => {
        openSocketRef.current();
      }, delayMs);
    };
  }, [clearReconnectTimer]);

  useEffect(() => {
    stopStreamRef.current = stopStream;
    openSocketRef.current = openSocket;
  }, [stopStream, openSocket]);

  useEffect(() => {
    return () => {
      stopStreamRef.current();
    };
  }, []);

  const startStream = useCallback(async () => {
    if (isStartingRef.current) return;
    isStartingRef.current = true;
    try {
      setError(null);
      reconnectAttemptsRef.current = 0;

      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      mediaStreamRef.current = stream;

      const AudioContextClass =
        window.AudioContext || (window as WebkitWindow).webkitAudioContext;
      const audioCtx = new AudioContextClass({ sampleRate: TARGET_SAMPLE_RATE });
      audioContextRef.current = audioCtx;
      if (audioCtx.state === "suspended") {
        await audioCtx.resume();
      }

      const source = audioCtx.createMediaStreamSource(stream);
      sourceRef.current = source;

      // Silent gain node keeps browsers pumping audio frames without feedback.
      const silentGain = audioCtx.createGain();
      silentGain.gain.value = 0;
      silentGainRef.current = silentGain;
      silentGain.connect(audioCtx.destination);

      if (typeof AudioWorkletNode !== "undefined" && audioCtx.audioWorklet) {
        const blob = new Blob([WORKLET_SOURCE], { type: "application/javascript" });
        const url = URL.createObjectURL(blob);
        workletUrlRef.current = url;
        await audioCtx.audioWorklet.addModule(url);

        const workletNode = new AudioWorkletNode(audioCtx, "hahlou-capture-processor");
        workletNodeRef.current = workletNode;
        workletNode.port.onmessage = (e: MessageEvent<Float32Array>) => {
          sendPcmChunk(e.data, audioCtx.sampleRate);
        };
        source.connect(workletNode);
        workletNode.connect(silentGain);
      } else {
        const processor = audioCtx.createScriptProcessor(CHUNK_SAMPLES, 1, 1);
        scriptProcessorRef.current = processor;
        processor.onaudioprocess = (e) => {
          sendPcmChunk(e.inputBuffer.getChannelData(0), audioCtx.sampleRate);
        };
        source.connect(processor);
        processor.connect(silentGain);
      }

      openSocket();
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : "Could not access microphone";
      console.error("Failed to start audio stream:", err);
      setError(msg);
      stopStreamRef.current();
    } finally {
      isStartingRef.current = false;
    }
  }, [openSocket, sendPcmChunk]);

  return {
    isStreaming,
    latestResult,
    error,
    startStream,
    stopStream,
  };
}
