

const { execFile } = require('child_process');

const MAX_BUFFER = 8 * 1024 * 1024; 

function run(cmd, args, opt = {}) {
  const timeout = opt.timeout || 120000;
  return new Promise((resolve, reject) => {
    execFile(cmd, args, { timeout, encoding: 'utf8', maxBuffer: MAX_BUFFER }, (err, stdout, stderr) => {
      if (err) {

        err.stdout = stdout;
        err.stderr = stderr;
        return reject(err);
      }
      resolve({ stdout: stdout || '', stderr: stderr || '' });
    });
  });
}

module.exports = { run };
