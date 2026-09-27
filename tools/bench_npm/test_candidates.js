const performance = require('perf_hooks').performance;

async function testRumess() {
    console.log("--- Testing Candidate B: @rumess/nepse-api ---");
    const t0 = performance.now();
    try {
        const { Nepse } = require('@rumess/nepse-api');
        const nepse = new Nepse();
        const t1 = performance.now();
        console.log(`Rumess require/init time: ${(t1 - t0).toFixed(2)} ms`);

        // Test methods
        const methods = ['getMarketStatus', 'getTodayPrice', 'getLiveMarket', 'getLivePrices'];
        for (const m of methods) {
            if (typeof nepse[m] === 'function') {
                const start = performance.now();
                try {
                    const res = await nepse[m]();
                    const end = performance.now();
                    console.log(`  ${m}(): status OK, duration: ${(end - start).toFixed(2)} ms, data type: ${typeof res}, length: ${Array.isArray(res) ? res.length : 'N/A'}`);
                    if (res) console.log(`  Sample:`, JSON.stringify(res).slice(0, 150));
                } catch (err) {
                    const end = performance.now();
                    console.log(`  ${m}(): FAILED (${err.message}), duration: ${(end - start).toFixed(2)} ms`);
                }
            } else {
                console.log(`  ${m}(): NOT IMPLEMENTED on class`);
            }
        }
    } catch (e) {
        console.log(`Rumess initialization failed: ${e.message}`);
    }
}

async function testUnofficial() {
    console.log("\n--- Testing Candidate C: nepse-api-unofficial ---");
    const t0 = performance.now();
    try {
        const pkg = require('nepse-api-unofficial');
        const t1 = performance.now();
        console.log(`Unofficial require time: ${(t1 - t0).toFixed(2)} ms`);
        console.log(`Keys in nepse-api-unofficial:`, Object.keys(pkg));

        // Test available functions/classes
        const NepseApi = pkg.NepseApi || pkg.Nepse || pkg.default || pkg;
        if (typeof NepseApi === 'function' || typeof NepseApi === 'object') {
            const api = typeof NepseApi === 'function' ? new NepseApi() : NepseApi;
            for (const key of Object.keys(api)) {
                if (typeof api[key] === 'function') {
                    const start = performance.now();
                    try {
                        const res = await api[key]();
                        const end = performance.now();
                        console.log(`  ${key}(): status OK, duration: ${(end - start).toFixed(2)} ms, data:`, JSON.stringify(res).slice(0, 150));
                    } catch (err) {
                        const end = performance.now();
                        console.log(`  ${key}(): FAILED (${err.message}), duration: ${(end - start).toFixed(2)} ms`);
                    }
                }
            }
        }
    } catch (e) {
        console.log(`Unofficial initialization failed: ${e.message}`);
    }
}

async function main() {
    await testRumess();
    await testUnofficial();
}

main();
