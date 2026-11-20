'use strict';
const fs = require('node:fs/promises');
const path = require('node:path');
const {serverUrl} = require('./server-url.cjs');
module.exports = {
  packagerConfig: {asar:true, executableName:'ReproProof', appBundleId:'org.reproproof.desktop',
    ignore:[/^\/out(?:\/|$)/,/^\/test(?:\/|$)/,/^\/scripts(?:\/|$)/,/^\/node_modules(?:\/|$)/],
    ...(process.env.ELECTRON_ZIP_DIR ? {electronZipDir:path.resolve(process.env.ELECTRON_ZIP_DIR)} : {})},
  rebuildConfig: {},
  makers: [{name:'@electron-forge/maker-squirrel', config:{name:'ReproProof', setupExe:'ReproProof-Setup.exe'}}],
  hooks: {
    prePackage: async () => {
      const origin=serverUrl(process.env.REPROPROOF_SERVER_URL || 'http://127.0.0.1:8765');
      await fs.writeFile(path.join(__dirname,'runtime-server.json'),JSON.stringify({origin}));
    }
  }
};
