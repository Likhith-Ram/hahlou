/**
 * services/telecomBridge.ts — Typed bridge over NativeModules.HahlouTelecom.
 *
 * Safe on Expo Go and Web where the native module is absent: capabilities
 * report false, role checks fall back cleanly, CCF MMI dialing uses Linking,
 * and startNativePcmStream throws a clear Error explaining that a custom dev
 * or production build is required.
 */

import {
  Linking,
  NativeEventEmitter,
  NativeModules,
  Platform,
  type EmitterSubscription,
} from 'react-native';

export type CarrierId = 'jio' | 'airtel' | 'vi' | 'bsnl' | 'other';

export interface TelecomCapabilities {
  nativeModuleAvailable: boolean;
  platform: 'android' | 'ios' | 'web';
  supportsCallScreeningRole: boolean;
  supportsDialerRole: boolean;
  supportsLivePcmStream: boolean;
  supportsCallDirectory: boolean;
  supportsLiveLookup: boolean;
}

export interface TelecomRoleStatus {
  callScreeningHeld: boolean;
  defaultDialerHeld: boolean;
  callDirectoryEnabled: boolean;
  note: string;
}

export interface CcfMmiCodes {
  carrier: CarrierId;
  carrierLabel: string;
  activateAll: string;
  onBusy: string;
  onNoAnswer: string;
  onUnreachable: string;
  deactivateAll: string;
  dualSimHint: string;
}

export interface CallDirectorySyncEntry {
  phoneE164: string;
  label: string;
  action: 'allow' | 'block';
}

export interface IncomingCallEvent {
  phoneE164: string;
  decision: 'blocked' | 'allowed' | 'high_risk' | 'unknown';
  label?: string;
  verificationStatus?: number;
}

interface HahlouTelecomNativeModule {
  getRoleStatus?: () => Promise<Partial<TelecomRoleStatus>>;
  requestCallScreeningRole?: () => Promise<boolean>;
  requestDialerRole?: () => Promise<boolean>;
  syncCallDirectory?: (
    entries: CallDirectorySyncEntry[],
  ) => Promise<{ synced?: number; nativeApplied?: boolean }>;
  startPcmStream?: () => Promise<boolean>;
  stopPcmStream?: () => Promise<void>;
  dialMmiCode?: (code: string) => Promise<boolean>;
  addListener?: (eventName: string) => void;
  removeListeners?: (count: number) => void;
}

const PCM_CHUNK_EVENT = 'HahlouPcmChunk';
const INCOMING_CALL_EVENT = 'HahlouIncomingCall';

const CARRIER_METADATA: Record<CarrierId, { label: string; dualSimHint: string }> = {
  jio: {
    label: 'Reliance Jio',
    dualSimHint:
      'Dual-SIM: Dial using your Jio SIM slot. On Jio VoLTE/Wi-Fi Calling, if **004* returns an MMI error on prepaid, dial *67*, *61*, and *62* separately or configure Call Forwarding in SIM Settings (active Jio plan required).',
  },
  airtel: {
    label: 'Bharti Airtel',
    dualSimHint:
      'Dual-SIM: Dial using your Airtel SIM slot. Some Airtel VoLTE prepaid and roaming plans reject combined **004*; apply *67* (busy), *61* (no answer), and *62* (unreachable) individually and verify with a test call.',
  },
  vi: {
    label: 'Vi (Vodafone Idea)',
    dualSimHint:
      'Dual-SIM: Dial using your Vi SIM slot. Ensure VoLTE is active and test forwarding with Wi-Fi Calling enabled; fall back to *67*, *61*, and *62* individually if **004* is rejected.',
  },
  bsnl: {
    label: 'BSNL',
    dualSimHint:
      'Dual-SIM: Dial using your BSNL SIM slot. BSNL circles may require individual *67*, *61*, and *62* activation with active incoming validity.',
  },
  other: {
    label: 'Other / International Carrier',
    dualSimHint:
      'Dual-SIM: Select the protected SIM slot when dialing MMI codes. If **004* fails over VoLTE/IMS, configure *67*, *61*, and *62* separately or via device Phone/SIM Call Forwarding settings.',
  },
};

function getNativeTelecom(): HahlouTelecomNativeModule | null {
  if (Platform.OS === 'web') {
    return null;
  }
  const mod = (NativeModules as Record<string, unknown> | undefined)?.HahlouTelecom as
    | HahlouTelecomNativeModule
    | undefined;
  return mod ?? null;
}

let cachedEmitter: NativeEventEmitter | null = null;
let cachedEmitterModule: HahlouTelecomNativeModule | null = null;
let activePcmSubscription: EmitterSubscription | null = null;

function getEventEmitter(): NativeEventEmitter | null {
  const nativeMod = getNativeTelecom();
  if (!nativeMod) {
    return null;
  }
  if (!cachedEmitter || cachedEmitterModule !== nativeMod) {
    cachedEmitter = new NativeEventEmitter(
      nativeMod as unknown as ConstructorParameters<typeof NativeEventEmitter>[0],
    );
    cachedEmitterModule = nativeMod;
  }
  return cachedEmitter;
}

function getPlatformKind(): 'android' | 'ios' | 'web' {
  if (Platform.OS === 'android') return 'android';
  if (Platform.OS === 'ios') return 'ios';
  return 'web';
}

function parseIosMajorVersion(): number {
  if (Platform.OS !== 'ios') return 0;
  const ver = Platform.Version;
  if (typeof ver === 'number') {
    return Number.isFinite(ver) ? Math.floor(ver) : 0;
  }
  if (typeof ver === 'string') {
    const parsed = Number.parseInt(ver.split('.')[0] ?? '', 10);
    return Number.isFinite(parsed) ? parsed : 0;
  }
  return 0;
}

function parseAndroidApiLevel(): number {
  if (Platform.OS !== 'android') return 0;
  const ver = Platform.Version;
  if (typeof ver === 'number') {
    return Number.isFinite(ver) ? ver : 0;
  }
  if (typeof ver === 'string') {
    const parsed = Number.parseInt(ver, 10);
    return Number.isFinite(parsed) ? parsed : 0;
  }
  return 0;
}

function normalizeDidDigits(screeningDid: string): string {
  const digits = (screeningDid || '').replace(/\D+/g, '');
  if (digits.length < 3) {
    throw new Error('Screening DID must contain at least 3 phone digits.');
  }
  return digits;
}

function normalizeSyncEntry(entry: CallDirectorySyncEntry): CallDirectorySyncEntry | null {
  const raw = (entry.phoneE164 || '').trim();
  if (!raw) return null;
  const hasPlus = raw.startsWith('+');
  const digits = raw.replace(/\D+/g, '');
  if (digits.length < 4 || digits.length > 15) {
    return null;
  }
  const phoneE164 = hasPlus ? `+${digits}` : `+${digits}`;
  const label = (entry.label || '').trim() || (entry.action === 'block' ? 'Blocked Caller' : 'Trusted Caller');
  const action: 'allow' | 'block' = entry.action === 'block' ? 'block' : 'allow';
  return { phoneE164, label, action };
}

function extractBase64Chunk(payload: unknown): string | null {
  if (typeof payload === 'string') {
    return payload.length > 0 ? payload : null;
  }
  if (payload && typeof payload === 'object') {
    const record = payload as Record<string, unknown>;
    if (typeof record.pcmBase64 === 'string' && record.pcmBase64.length > 0) {
      return record.pcmBase64;
    }
    if (typeof record.data === 'string' && record.data.length > 0) {
      return record.data;
    }
  }
  return null;
}

export function getTelecomCapabilities(): TelecomCapabilities {
  const platform = getPlatformKind();
  const nativeMod = getNativeTelecom();
  const nativeModuleAvailable = nativeMod !== null;

  if (!nativeModuleAvailable) {
    return {
      nativeModuleAvailable: false,
      platform,
      supportsCallScreeningRole: false,
      supportsDialerRole: false,
      supportsLivePcmStream: false,
      supportsCallDirectory: false,
      supportsLiveLookup: false,
    };
  }

  if (platform === 'android') {
    const apiLevel = parseAndroidApiLevel();
    return {
      nativeModuleAvailable: true,
      platform,
      supportsCallScreeningRole: apiLevel === 0 || apiLevel >= 29,
      supportsDialerRole: true,
      supportsLivePcmStream: typeof nativeMod.startPcmStream === 'function',
      supportsCallDirectory: false,
      supportsLiveLookup: false,
    };
  }

  const iosMajor = parseIosMajorVersion();
  return {
    nativeModuleAvailable: true,
    platform,
    supportsCallScreeningRole: false,
    supportsDialerRole: false,
    supportsLivePcmStream: typeof nativeMod.startPcmStream === 'function',
    supportsCallDirectory: true,
    supportsLiveLookup: iosMajor >= 18,
  };
}

export async function getRoleStatus(): Promise<TelecomRoleStatus> {
  const nativeMod = getNativeTelecom();
  if (!nativeMod || typeof nativeMod.getRoleStatus !== 'function') {
    return {
      callScreeningHeld: false,
      defaultDialerHeld: false,
      callDirectoryEnabled: false,
      note: 'Hahlou native telecom module is unavailable on Expo Go or Web. Use an EAS development/production build to manage call screening roles.',
    };
  }

  const raw = await nativeMod.getRoleStatus();
  return {
    callScreeningHeld: Boolean(raw?.callScreeningHeld),
    defaultDialerHeld: Boolean(raw?.defaultDialerHeld),
    callDirectoryEnabled: Boolean(raw?.callDirectoryEnabled),
    note: typeof raw?.note === 'string' ? raw.note : '',
  };
}

export async function requestCallScreeningRole(): Promise<boolean> {
  const nativeMod = getNativeTelecom();
  if (!nativeMod || typeof nativeMod.requestCallScreeningRole !== 'function') {
    return false;
  }
  return Boolean(await nativeMod.requestCallScreeningRole());
}

export async function requestDialerRole(): Promise<boolean> {
  const nativeMod = getNativeTelecom();
  if (!nativeMod || typeof nativeMod.requestDialerRole !== 'function') {
    return false;
  }
  return Boolean(await nativeMod.requestDialerRole());
}

export async function syncCallDirectoryNumbers(
  entries: CallDirectorySyncEntry[],
): Promise<{ synced: number; nativeApplied: boolean }> {
  const deduped = new Map<string, CallDirectorySyncEntry>();
  for (const item of entries) {
    const normalized = normalizeSyncEntry(item);
    if (normalized) {
      deduped.set(normalized.phoneE164, normalized);
    }
  }

  const sorted = Array.from(deduped.values()).sort((a, b) => {
    const numA = BigInt(a.phoneE164.slice(1));
    const numB = BigInt(b.phoneE164.slice(1));
    return numA < numB ? -1 : numA > numB ? 1 : 0;
  });

  const nativeMod = getNativeTelecom();
  if (!nativeMod || typeof nativeMod.syncCallDirectory !== 'function') {
    return { synced: sorted.length, nativeApplied: false };
  }

  const res = await nativeMod.syncCallDirectory(sorted);
  return {
    synced: typeof res?.synced === 'number' ? res.synced : sorted.length,
    nativeApplied: Boolean(res?.nativeApplied),
  };
}

export async function stopNativePcmStream(): Promise<void> {
  if (activePcmSubscription) {
    activePcmSubscription.remove();
    activePcmSubscription = null;
  }
  const nativeMod = getNativeTelecom();
  if (nativeMod && typeof nativeMod.stopPcmStream === 'function') {
    await nativeMod.stopPcmStream();
  }
}

export async function startNativePcmStream(
  onBase64Pcm16k: (b64: string) => void,
): Promise<() => Promise<void>> {
  const nativeMod = getNativeTelecom();
  const emitter = getEventEmitter();
  if (!nativeMod || !emitter || typeof nativeMod.startPcmStream !== 'function') {
    throw new Error(
      'Native 16 kHz PCM streaming requires the HahlouTelecom native module (unavailable in Expo Go and Web). Build with EAS / expo prebuild.',
    );
  }

  if (activePcmSubscription) {
    await stopNativePcmStream();
  }

  const subscription = emitter.addListener(PCM_CHUNK_EVENT, (payload: unknown) => {
    const chunk = extractBase64Chunk(payload);
    if (chunk) {
      onBase64Pcm16k(chunk);
    }
  });
  activePcmSubscription = subscription;

  try {
    await nativeMod.startPcmStream();
  } catch (err) {
    if (activePcmSubscription === subscription) {
      activePcmSubscription = null;
    }
    subscription.remove();
    throw err;
  }

  let stopped = false;
  return async () => {
    if (stopped) return;
    stopped = true;
    if (activePcmSubscription === subscription) {
      activePcmSubscription = null;
    }
    subscription.remove();
    if (typeof nativeMod.stopPcmStream === 'function') {
      await nativeMod.stopPcmStream();
    }
  };
}

export function subscribeIncomingCalls(
  onIncomingCall: (event: IncomingCallEvent) => void,
): () => void {
  const emitter = getEventEmitter();
  if (!emitter) {
    return () => {};
  }
  const sub = emitter.addListener(INCOMING_CALL_EVENT, (payload: unknown) => {
    if (payload && typeof payload === 'object') {
      const record = payload as Record<string, unknown>;
      if (typeof record.phoneE164 === 'string') {
        onIncomingCall({
          phoneE164: record.phoneE164,
          decision:
            record.decision === 'blocked' ||
            record.decision === 'allowed' ||
            record.decision === 'high_risk'
              ? record.decision
              : 'unknown',
          label: typeof record.label === 'string' ? record.label : undefined,
          verificationStatus:
            typeof record.verificationStatus === 'number'
              ? record.verificationStatus
              : undefined,
        });
      }
    }
  });
  return () => sub.remove();
}

export function buildCcfMmiCodes(carrier: CarrierId, screeningDid: string): CcfMmiCodes {
  const did = normalizeDidDigits(screeningDid);
  const meta = CARRIER_METADATA[carrier] ?? CARRIER_METADATA.other;

  return {
    carrier,
    carrierLabel: meta.label,
    activateAll: `**004*${did}#`,
    onBusy: `*67*${did}#`,
    onNoAnswer: `*61*${did}#`,
    onUnreachable: `*62*${did}#`,
    deactivateAll: '##004#',
    dualSimHint: meta.dualSimHint,
  };
}

export async function dialMmiCode(mmiCode: string): Promise<boolean> {
  const cleaned = (mmiCode || '').replace(/\s+/g, '');
  if (!cleaned || !/^[0-9*#+]+$/.test(cleaned)) {
    return false;
  }

  const nativeMod = getNativeTelecom();
  if (nativeMod && typeof nativeMod.dialMmiCode === 'function') {
    try {
      return Boolean(await nativeMod.dialMmiCode(cleaned));
    } catch {
      // Fall through to Linking fallback if native dial fails
    }
  }

  // Encode '#' as '%23' so OS URI parsers do not treat '#' as a URL fragment.
  const encoded = encodeURIComponent(cleaned).replace(/%2B/gi, '+');
  const telUri = `tel:${encoded}`;
  try {
    await Linking.openURL(telUri);
    return true;
  } catch {
    return false;
  }
}
