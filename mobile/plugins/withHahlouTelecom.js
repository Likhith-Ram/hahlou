/**
 * Expo Config Plugin for Hahlou R4 Native Call Screening & Telecom Bridge.
 *
 * Configures Android CallScreeningService, InCallService, ConnectionService,
 * required telecom/audio permissions, native Kotlin module registration, and iOS
 * App Group + CallKit/BackgroundModes + Swift extension source templates.
 */

const fs = require('fs');
const path = require('path');
const {
  createRunOncePlugin,
  withAndroidManifest,
  withDangerousMod,
  withEntitlementsPlist,
  withInfoPlist,
} = require('@expo/config-plugins');

const PLUGIN_NAME = 'withHahlouTelecom';
const PLUGIN_VERSION = '1.0.0';
const APP_GROUP_ID = 'group.com.hahlou.app';

const ANDROID_PERMISSIONS = [
  'android.permission.RECORD_AUDIO',
  'android.permission.READ_CONTACTS',
  'android.permission.READ_PHONE_STATE',
  'android.permission.CALL_PHONE',
  'android.permission.ANSWER_PHONE_CALLS',
  'android.permission.FOREGROUND_SERVICE',
  'android.permission.FOREGROUND_SERVICE_MICROPHONE',
];

function ensurePermission(manifest, permissionName) {
  if (!manifest['uses-permission']) {
    manifest['uses-permission'] = [];
  }
  const exists = manifest['uses-permission'].some(
    (entry) => entry.$ && entry.$['android:name'] === permissionName,
  );
  if (!exists) {
    manifest['uses-permission'].push({
      $: { 'android:name': permissionName },
    });
  }
}

function upsertService(application, serviceName, serviceConfig) {
  if (!application.service) {
    application.service = [];
  }
  const idx = application.service.findIndex(
    (svc) => svc.$ && svc.$['android:name'] === serviceName,
  );
  if (idx >= 0) {
    application.service[idx] = serviceConfig;
  } else {
    application.service.push(serviceConfig);
  }
}

function copyDirFilesSync(srcDir, destDir) {
  if (!fs.existsSync(srcDir)) return;
  fs.mkdirSync(destDir, { recursive: true });
  for (const entry of fs.readdirSync(srcDir, { withFileTypes: true })) {
    const srcPath = path.join(srcDir, entry.name);
    const destPath = path.join(destDir, entry.name);
    if (entry.isDirectory()) {
      copyDirFilesSync(srcPath, destPath);
    } else if (entry.isFile()) {
      fs.copyFileSync(srcPath, destPath);
    }
  }
}

function patchMainApplication(androidRoot, packageName) {
  const pkgPath = packageName.replace(/\./g, path.sep);
  const javaDir = path.join(androidRoot, 'app', 'src', 'main', 'java', pkgPath);
  const ktFile = path.join(javaDir, 'MainApplication.kt');
  const javaFile = path.join(javaDir, 'MainApplication.java');

  if (fs.existsSync(ktFile)) {
    let content = fs.readFileSync(ktFile, 'utf8');
    if (!content.includes('HahlouTelecomPackage')) {
      const importLine = `import ${packageName}.telecom.HahlouTelecomPackage`;
      if (!content.includes(importLine)) {
        content = content.replace(
          /^(package\s+[^\r\n]+[\r\n]+)/,
          `$1\n${importLine}\n`,
        );
      }
      if (content.includes('PackageList(this).packages.apply {')) {
        content = content.replace(
          'PackageList(this).packages.apply {',
          'PackageList(this).packages.apply {\n              add(HahlouTelecomPackage())',
        );
      } else if (content.includes('PackageList(this).packages')) {
        content = content.replace(
          'PackageList(this).packages',
          'PackageList(this).packages.toMutableList().apply { add(HahlouTelecomPackage()) }',
        );
      }
      fs.writeFileSync(ktFile, content, 'utf8');
    }
  } else if (fs.existsSync(javaFile)) {
    let content = fs.readFileSync(javaFile, 'utf8');
    if (!content.includes('HahlouTelecomPackage')) {
      const importLine = `import ${packageName}.telecom.HahlouTelecomPackage;`;
      if (!content.includes(importLine)) {
        content = content.replace(
          /^(package\s+[^\r\n]+;[\r\n]+)/,
          `$1\n${importLine}\n`,
        );
      }
      content = content.replace(
        'return packages;',
        'packages.add(new HahlouTelecomPackage());\n      return packages;',
      );
      fs.writeFileSync(javaFile, content, 'utf8');
    }
  }
}

const withHahlouTelecom = (config) => {
  const pkgName = config.android?.package || 'com.hahlou.app';

  // 1. AndroidManifest permissions & telecom services
  config = withAndroidManifest(config, (cfg) => {
    const manifest = cfg.modResults.manifest;
    for (const perm of ANDROID_PERMISSIONS) {
      ensurePermission(manifest, perm);
    }

    const app = manifest.application?.[0];
    if (app) {
      upsertService(app, '.telecom.HahlouCallScreeningService', {
        $: {
          'android:name': '.telecom.HahlouCallScreeningService',
          'android:permission': 'android.permission.BIND_SCREENING_SERVICE',
          'android:exported': 'true',
        },
        'intent-filter': [
          {
            action: [{ $: { 'android:name': 'android.telecom.CallScreeningService' } }],
          },
        ],
      });

      upsertService(app, '.telecom.HahlouInCallService', {
        $: {
          'android:name': '.telecom.HahlouInCallService',
          'android:permission': 'android.permission.BIND_INCALL_SERVICE',
          'android:exported': 'true',
        },
        'meta-data': [
          {
            $: {
              'android:name': 'android.telecom.IN_CALL_SERVICE_UI',
              'android:value': 'true',
            },
          },
        ],
        'intent-filter': [
          {
            action: [{ $: { 'android:name': 'android.telecom.InCallService' } }],
          },
        ],
      });

      upsertService(app, '.telecom.HahlouConnectionService', {
        $: {
          'android:name': '.telecom.HahlouConnectionService',
          'android:permission': 'android.permission.BIND_TELECOM_CONNECTION_SERVICE',
          'android:exported': 'true',
        },
        'intent-filter': [
          {
            action: [{ $: { 'android:name': 'android.telecom.ConnectionService' } }],
          },
        ],
      });
    }

    return cfg;
  });

  // 2. Android native Kotlin sources + MainApplication wiring
  config = withDangerousMod(config, [
    'android',
    async (cfg) => {
      const projectRoot = cfg.modRequest.projectRoot;
      const androidRoot = cfg.modRequest.platformProjectRoot;
      const srcTelecomDir = path.join(projectRoot, 'native', 'android', 'com', 'hahlou', 'app', 'telecom');
      const pkgPath = pkgName.replace(/\./g, path.sep);
      const destTelecomDir = path.join(androidRoot, 'app', 'src', 'main', 'java', pkgPath, 'telecom');

      copyDirFilesSync(srcTelecomDir, destTelecomDir);
      patchMainApplication(androidRoot, pkgName);
      return cfg;
    },
  ]);

  // 3. iOS App Group entitlements
  config = withEntitlementsPlist(config, (cfg) => {
    const groups = Array.isArray(cfg.modResults['com.apple.security.application-groups'])
      ? cfg.modResults['com.apple.security.application-groups']
      : [];
    if (!groups.includes(APP_GROUP_ID)) {
      groups.push(APP_GROUP_ID);
    }
    cfg.modResults['com.apple.security.application-groups'] = groups;
    return cfg;
  });

  // 4. iOS Info.plist background modes
  config = withInfoPlist(config, (cfg) => {
    const bgModes = Array.isArray(cfg.modResults.UIBackgroundModes)
      ? cfg.modResults.UIBackgroundModes
      : [];
    for (const mode of ['voip', 'audio', 'fetch']) {
      if (!bgModes.includes(mode)) {
        bgModes.push(mode);
      }
    }
    cfg.modResults.UIBackgroundModes = bgModes;
    return cfg;
  });

  // 5. iOS Swift / ObjC bridge templates copy
  config = withDangerousMod(config, [
    'ios',
    async (cfg) => {
      const projectRoot = cfg.modRequest.projectRoot;
      const iosRoot = cfg.modRequest.platformProjectRoot;
      const appName = cfg.modRequest.projectName || 'Hahlou';
      const srcIosDir = path.join(projectRoot, 'native', 'ios');
      const destIosDir = path.join(iosRoot, appName, 'Telecom');
      copyDirFilesSync(srcIosDir, destIosDir);
      return cfg;
    },
  ]);

  return config;
};

module.exports = createRunOncePlugin(withHahlouTelecom, PLUGIN_NAME, PLUGIN_VERSION);
