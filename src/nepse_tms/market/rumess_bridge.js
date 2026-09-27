/**
 * Lightweight Node.js bridge for @rumess/nepse-api.
 * Used by RumessMarketDataProvider and HistoricalMarketDataProvider in nepse_tms.
 */

const path = require('path');

async function main() {
    let Nepse;
    try {
        try {
            Nepse = require('@rumess/nepse-api').Nepse;
        } catch (e1) {
            const benchPath = path.resolve(__dirname, '../../../tools/bench_npm/node_modules/@rumess/nepse-api');
            Nepse = require(benchPath).Nepse;
        }

        const nepse = new Nepse();
        const mode = process.argv[2];

        if (mode === '--history') {
            const symbol = (process.argv[3] || '').toUpperCase().trim();
            const size = process.argv[4] || 100;
            if (!symbol) {
                console.error(JSON.stringify({ error: 'Symbol argument required' }));
                process.exit(1);
            }
            const idMap = await nepse.getSecuritySymbolIdKeymap();
            const secId = idMap.get(symbol);
            if (!secId) {
                console.error(JSON.stringify({ error: `Security symbol ${symbol} not found` }));
                process.exit(1);
            }
            const data = await nepse.requestGETAPI(`/api/nots/market/security/price/${secId}?size=${size}`);
            console.log(JSON.stringify(data));
        } else if (mode === '--history-all' || mode === '--history-multi') {
            const size = process.argv[4] || process.argv[3] || 100;
            const idMap = await nepse.getSecuritySymbolIdKeymap();
            let symbols = [];

            if (mode === '--history-multi' && process.argv[3]) {
                const symbolsRaw = process.argv[3] || '';
                symbols = symbolsRaw.split(',').map(s => s.trim().toUpperCase()).filter(Boolean);
            } else {
                // Fetch all active live market symbols
                try {
                    const live = await nepse.getLiveMarket();
                    if (Array.isArray(live)) {
                        symbols = live.map(x => x.symbol || x.securityName || x.scrip).filter(Boolean);
                    }
                } catch (e) {
                    symbols = Array.from(idMap.keys());
                }
            }

            const results = {};
            const chunkSize = 25;
            for (let i = 0; i < symbols.length; i += chunkSize) {
                const chunk = symbols.slice(i, i + chunkSize);
                await Promise.all(chunk.map(async sym => {
                    const secId = idMap.get(sym);
                    if (secId) {
                        try {
                            const data = await nepse.requestGETAPI(`/api/nots/market/security/price/${secId}?size=${size}`);
                            results[sym] = data.content || [];
                        } catch (e) {
                            results[sym] = [];
                        }
                    }
                }));
            }
            console.log(JSON.stringify(results));
        } else {
            const data = await nepse.getLiveMarket();
            console.log(JSON.stringify(data));
        }
    } catch (err) {
        console.error(JSON.stringify({ error: err.message || String(err) }));
        process.exit(1);
    }
}

main();
