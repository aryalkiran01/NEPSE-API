/**
 * Lightweight Node.js bridge for @rumess/nepse-api.
 * Used by RumessMarketDataProvider in nepse_tms.
 */

const path = require('path');

async function main() {
    let Nepse;
    try {
        // Try local node_modules first, then tools/bench_npm/node_modules
        try {
            Nepse = require('@rumess/nepse-api').Nepse;
        } catch (e1) {
            const benchPath = path.resolve(__dirname, '../../../tools/bench_npm/node_modules/@rumess/nepse-api');
            Nepse = require(benchPath).Nepse;
        }

        const nepse = new Nepse();
        const data = await nepse.getLiveMarket();
        console.log(JSON.stringify(data));
    } catch (err) {
        console.error(JSON.stringify({ error: err.message || String(err) }));
        process.exit(1);
    }
}

main();
