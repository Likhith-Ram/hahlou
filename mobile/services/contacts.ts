/**
 * services/contacts.ts — Thin SDK 58 wrapper around expo-contacts Contact.getAllDetails.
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

export async function fetchDeviceContacts(requestIfNeeded: boolean): Promise<{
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
    return { granted: false, contacts: [] };
  }

  const rows = await Contact.getAllDetails(
    [ContactField.GIVEN_NAME, ContactField.FAMILY_NAME, ContactField.PHONES],
    { limit: 500 },
  );

  const list: DeviceContact[] = [];
  for (let i = 0; i < rows.length; i++) {
    const r = rows[i];
    const phone = r.phones?.[0]?.number?.trim();
    if (!phone) continue;
    const fullName = [r.givenName, r.familyName].filter(Boolean).join(' ').trim();
    list.push({
      id: (r as { id?: string }).id || `${phone}-${i}`,
      name: fullName || phone,
      phone,
    });
  }

  list.sort((a, b) => a.name.localeCompare(b.name));
  return { granted: true, contacts: list };
}
