// Finds uv, the program that runs the Python scripts, or fetches a private copy of it.
const { execFile } = require('child_process');
const crypto = require('crypto');
const fs = require('fs');
const os = require('os');
const path = require('path');

const WINDOWS = process.platform === 'win32';
const VERSION = '0.14.0';
// From https://github.com/astral-sh/uv/releases/tag/0.14.0. Change the version and the checksums together.
const FILES = {
  'win32-x64': ['uv-x86_64-pc-windows-msvc.zip', '4599e5fcab7f4eb1c1524c2ead0a95f825971b5d32015cdc22477193b4b7e27f'],
  'win32-arm64': ['uv-aarch64-pc-windows-msvc.zip', '8499027486706f43a068b484e8ff22cc2eafe84d9207da46de848832544ff404'],
  'darwin-x64': ['uv-x86_64-apple-darwin.tar.gz', '07fdb9ee2c47f75a690aa112499a47795d16f4d4c6003e1fb039d129a7f75f45'],
  'darwin-arm64': ['uv-aarch64-apple-darwin.tar.gz', '9f29a3f22aff771cb5695eb5e3f77e359177e6d09ea0278b0aa3928ec6b63fb1'],
  'linux-x64': ['uv-x86_64-unknown-linux-musl.tar.gz', 'faea6f7a44be208b108a0356a889cad02491e558920276c8622cf8c9d2caca08'],
  'linux-arm64': ['uv-aarch64-unknown-linux-musl.tar.gz', 'b2e6fd5c9810c7a510850c23d53b673c46c38cbdf88c20c20a4e2f2fcc6c699c'],
};

const privateFolder = storage => path.join(storage, `uv-${VERSION}`);

/** The user's own uv if there is one, else the private copy, else undefined. */
function findUv(storage, windowless = false) {
  const file = WINDOWS ? (windowless ? 'uvw.exe' : 'uv.exe') : 'uv'; // uvw opens no console window
  const folders = [...(process.env.PATH || '').split(path.delimiter), path.join(os.homedir(), '.local', 'bin'), privateFolder(storage)];
  return folders.filter(Boolean).map(folder => path.join(folder, file)).find(found => fs.existsSync(found));
}

/** Downloads uv into the extension's own folder. Nothing else on the computer changes. */
async function installUv(storage, [name, checksum] = FILES[`${process.platform}-${process.arch}`] || []) {
  if (!name) throw new Error(`There is no automatic setup for ${process.platform} ${process.arch}. Please install uv yourself.`);
  const response = await fetch(`https://github.com/astral-sh/uv/releases/download/${VERSION}/${name}`,
    { signal: AbortSignal.timeout(300000) });
  if (!response.ok) throw new Error(`The download of uv failed (${response.status}).`);
  const data = Buffer.from(await response.arrayBuffer());
  if (crypto.createHash('sha256').update(data).digest('hex') !== checksum) {
    throw new Error('The downloaded uv file is not the expected one, so it was not used.');
  }
  await fs.promises.mkdir(storage, { recursive: true });
  const work = await fs.promises.mkdtemp(path.join(storage, 'download-'));
  try {
    const archive = path.join(work, name), unpacked = path.join(work, 'uv');
    await fs.promises.writeFile(archive, data);
    await fs.promises.mkdir(unpacked);
    // The tar of Windows also opens zip files. Another tar in PATH, such as that of Git, does not.
    const tar = WINDOWS ? path.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'tar.exe') : 'tar';
    const strip = name.endsWith('.zip') ? [] : ['--strip-components=1'];
    await new Promise((resolve, reject) => execFile(tar, ['-xf', archive, '-C', unpacked, ...strip], { windowsHide: true },
      error => error ? reject(error) : resolve()));
    // The finished folder appears in one step, so another VS Code window never sees half of it.
    await fs.promises.rename(unpacked, privateFolder(storage)).catch(error => {
      if (!fs.existsSync(privateFolder(storage))) throw error; // else another window was faster
    });
  } finally {
    await fs.promises.rm(work, { recursive: true, force: true });
  }
}

let installing;
/** The path of uv. Calls started() before a download, and downloads only once at a time. */
async function getUv(storage, { windowless = false, started = () => {} } = {}) {
  if (!findUv(storage, windowless)) {
    started();
    installing = installing || installUv(storage).finally(() => { installing = undefined; });
    await installing;
  }
  return findUv(storage, windowless);
}

module.exports = { findUv, installUv, getUv };
