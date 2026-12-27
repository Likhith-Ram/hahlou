/**
 * app/(tabs)/history.tsx — Legacy route redirected to Recents.
 */

import { Redirect } from 'expo-router';
import React from 'react';

export default function LegacyHistoryRedirect() {
  return <Redirect href="/(tabs)" />;
}
