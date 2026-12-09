const assert = require('node:assert/strict');

const price = require('./price.cjs');

assert.equal(price(0), 0);
