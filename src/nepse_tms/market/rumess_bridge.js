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
        if (typeof nepse.setTLSVerification === 'function') {
            nepse.setTLSVerification(false);
        }
        const mode = process.argv[2];

        if (mode === '--daemon' || mode === '--interactive') {
            const readline = require('readline');
            const rl = readline.createInterface({
                input: process.stdin,
                output: process.stdout,
                terminal: false
            });

            rl.on('close', () => {
                process.exit(0);
            });

            rl.on('line', async (line) => {
                const trimmed = line.trim();
                if (!trimmed) return;
                try {
                    let req = {};
                    try { req = JSON.parse(trimmed); } catch (e) { req = { cmd: trimmed }; }
                    const cmd = (req.cmd || req.mode || 'live-full').toLowerCase();

                    if (cmd === 'exit' || cmd === 'quit') {
                        process.exit(0);
                    } else if (cmd === 'ping') {
                        console.log(JSON.stringify({ status: 'ok', pong: true }));
                    } else if (cmd === 'live-full' || cmd === 'live-all') {
                        let status = null, indices = [], summary = null, items = [];
                        try { status = await nepse.getMarketStatus(); } catch (e) {}
                        try { indices = await nepse.getNepseIndex(); } catch (e) {}
                        try { summary = await nepse.getMarketSummary(); } catch (e) {}
                        try {
                            const live = await nepse.getLiveMarket();
                            if (Array.isArray(live) && live.length > 0) items = live;
                        } catch (e) {}
                        if (!items.length) {
                            try {
                                const today = await nepse.getTodaysPriceVolumeHistory({ page: 0, size: 500 });
                                if (today && Array.isArray(today.content) && today.content.length > 0) items = today.content;
                            } catch (e) {}
                        }
                        console.log(JSON.stringify({ marketStatus: status, indices, summary, items }));
                    } else if (cmd === 'history') {
                        const symbol = (req.symbol || '').toUpperCase().trim();
                        const size = req.size || 100;
                        const idMap = await nepse.getSecuritySymbolIdKeymap();
                        const secId = idMap.get(symbol);
                        if (!secId) {
                            console.log(JSON.stringify({ error: `Security symbol ${symbol} not found` }));
                        } else {
                            const data = await nepse.requestGETAPI(`/api/nots/market/security/price/${secId}?size=${size}`);
                            console.log(JSON.stringify(data));
                        }
                    } else {
                        console.log(JSON.stringify({ error: `Unknown daemon command: ${cmd}` }));
                    }
                } catch (err) {
                    console.log(JSON.stringify({ error: err.message || String(err) }));
                }
            });
            return;
        }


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
                // Fetch all active live market symbols or idMap keys
                try {
                    const todayData = await nepse.getTodaysPriceVolumeHistory({ page: 0, size: 500 });
                    if (todayData && Array.isArray(todayData.content) && todayData.content.length > 0) {
                        symbols = todayData.content.map(x => x.symbol).filter(Boolean);
                    } else {
                        const live = await nepse.getLiveMarket();
                        if (Array.isArray(live) && live.length > 0) {
                            symbols = live.map(x => x.symbol || x.securityName || x.scrip).filter(Boolean);
                        }
                    }
                } catch (e) {
                    // fallback to idMap keys
                }
                if (!symbols.length) {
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
        } else if (mode === '--live-full' || mode === '--live-all') {
            // Returns combined live status, indices, summary, and items
            let status = null;
            let indices = [];
            let summary = null;
            let items = [];

            try {
                status = await nepse.getMarketStatus();
            } catch (e) {}

            try {
                indices = await nepse.getNepseIndex();
            } catch (e) {}

            try {
                summary = await nepse.getMarketSummary();
            } catch (e) {}

            try {
                const live = await nepse.getLiveMarket();
                if (Array.isArray(live) && live.length > 0) {
                    items = live;
                }
            } catch (e) {}

            if (!items.length) {
                try {
                    const today = await nepse.getTodaysPriceVolumeHistory({ page: 0, size: 500 });
                    if (today && Array.isArray(today.content) && today.content.length > 0) {
                        items = today.content;
                    }
                } catch (e) {}
            }

            console.log(JSON.stringify({
                marketStatus: status,
                indices: indices,
                summary: summary,
                items: items,
            }));
        } else if (mode === '--market-summary') {
            let status = null;
            let indices = [];
            let summary = null;
            try { status = await nepse.getMarketStatus(); } catch (e) {}
            try { indices = await nepse.getNepseIndex(); } catch (e) {}
            try { summary = await nepse.getMarketSummary(); } catch (e) {}
            console.log(JSON.stringify({ marketStatus: status, indices, summary }));
        } else {
            // Default live market items
            let data = [];
            try {
                data = await nepse.getLiveMarket();
            } catch (e) {}
            if (!Array.isArray(data) || data.length === 0) {
                try {
                    const today = await nepse.getTodaysPriceVolumeHistory({ page: 0, size: 500 });
                    if (today && Array.isArray(today.content)) {
                        data = today.content;
                    }
                } catch (e) {}
            }
            console.log(JSON.stringify(data));
        }
    } catch (err) {
        console.error(JSON.stringify({ error: err.message || String(err) }));
        process.exit(1);
    }
}

main();
