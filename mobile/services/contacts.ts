/**
 * services/contacts.ts — Thin SDK 58 wrapper around expo-contacts Contact.getAllDetails.
 *
 * Extracts all phone numbers per contact (deduplicating normalized digits) and
 * caches results briefly to avoid repeated native bridge traversal across tab switches.
 */

import {
  Contact,
  ContactField,
  getPermissionsAsync,
  requestPermissionsAsync,
} from 'expo-contacts';
import { Platform } from 'react-native';

export interface DeviceContact {
  id: string;
  name: string;
  phone: string;
}

const CACHE_TTL_MS = 60_000;
let cachedContacts: DeviceContact[] | null = null;
let cachedAtMs = 0;

export function clearDeviceContactsCache(): void {
  cachedContacts = null;
  cachedAtMs = 0;
}

export async function fetchDeviceContacts(
  requestIfNeeded: boolean,
  forceRefresh: boolean = false,
): Promise<{
  granted: boolean;
  contacts: DeviceContact[];
}> {
  if (Platform.OS === 'web') {
    return { granted: false, contacts: [] };
  }

  let perm = await getPermissionsAsync();
  if (perm.status !== 'granted' && requestIfNeeded) {
    perm = await requestPermissionsAsync();
  }
  if (perm.status !== 'granted') {
    cachedContacts = null;
    cachedAtMs = 0;
    return { granted: false, contacts: [] };
  }

  const now = Date.now();
  if (!forceRefresh && cachedContacts && now - cachedAtMs < CACHE_TTL_MS) {
    return { granted: true, contacts: cachedContacts };
  }

  const rows = await Contact.getAllDetails(
    [ContactField.GIVEN_NAME, ContactField.FAMILY_NAME, ContactField.PHONES],
    { limit: 1000 },
  );

  const list: DeviceContact[] = [];
  const seenContactPhones = new Set<string>();

  for (let i = 0; i < rows.length; i++) {
    const r = rows[i];
    const phones = r.phones ?? [];
    const baseId = (r as { id?: string }).id || `contact-${i}`;
    const fullName = [r.givenName, r.familyName].filter(Boolean).join(' ').trim();

    for (let j = 0; j < phones.length; j++) {
      const rawPhone = phones[j]?.number?.trim();
      if (!rawPhone) continue;
      const digits = rawPhone.replace(/\D+/g, '');
      const dedupeKey = `${baseId}:${digits || rawPhone}`;
      if (seenContactPhones.has(dedupeKey)) continue;
      seenContactPhones.add(dedupeKey);

      list.push({
        id: j === 0 ? baseId : `${baseId}-${j}`,
        name: fullName || rawPhone,
        phone: rawPhone,
      });
    }
  }

  list.sort((a, b) => a.name.localeCompare(b.name));
  cachedContacts = list;
  cachedAtMs = now;
  return { granted: true, contacts: list };
}
