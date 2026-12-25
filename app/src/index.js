

const app = require('./app');

if (require.main === module) {
  app.main();
}

module.exports = { HELP: app.HELP, statusText: app.statusText, receiptFor: app.receiptFor, onMessage: app.onMessage };
