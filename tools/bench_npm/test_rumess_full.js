const { performance } = require('perf_hooks');
const { Nepse } = require('@rumess/nepse-api');

async function runBenchmark(iterations = 10) {
    console.log(`Starting @rumess/nepse-api benchmark with ${iterations} iterations...`);
    const nepse = new Nepse();
    const latencies = [];
    let successCount = 0;
    let failCount = 0;
    let sampleData = null;

    for (let i = 0; i < iterations; i++) {
        const start = performance.now();
        try {
            const res = await nepse.getLiveMarket();
            const end = performance.now();
            const dur = end - start;
            latencies.push(dur);
            successCount++;
            if (!sampleData && Array.isArray(res) && res.length > 0) {
                sampleData = res;
            }
            console.log(`  Iteration ${i+1}/${iterations}: OK in ${dur.toFixed(2)} ms (count: ${Array.isArray(res) ? res.length : 0})`);
        } catch (err) {
            const end = performance.now();
            failCount++;
            console.log(`  Iteration ${i+1}/${iterations}: FAILED (${err.message}) in ${(end - start).toFixed(2)} ms`);
        }
        // Conservative wait between requests to respect rate limits
        await new Promise(r => setTimeout(r, 1000));
    }

    if (latencies.length > 0) {
        latencies.sort((a, b) => a - b);
        const min = latencies[0];
        const max = latencies[latencies.length - 1];
        const sum = latencies.reduce((a, b) => a + b, 0);
        const avg = sum / latencies.length;
        const p50 = latencies[Math.floor(latencies.length * 0.5)];
        const p95 = latencies[Math.floor(latencies.length * 0.95)];
        const p99 = latencies[Math.floor(latencies.length * 0.99)];

        console.log("\n=== BENCHMARK RESULTS (@rumess/nepse-api) ===");
        console.log(`Total Requests: ${iterations}`);
        console.log(`Success Rate: ${((successCount / iterations) * 100).toFixed(1)}%`);
        console.log(`Failure Rate: ${((failCount / iterations) * 100).toFixed(1)}%`);
        console.log(`Min Latency: ${min.toFixed(2)} ms`);
        console.log(`Avg Latency: ${avg.toFixed(2)} ms`);
        console.log(`P50 Latency: ${p50.toFixed(2)} ms`);
        console.log(`P95 Latency: ${p95.toFixed(2)} ms`);
        console.log(`P99 Latency: ${p99.toFixed(2)} ms`);
        console.log(`Max Latency: ${max.toFixed(2)} ms`);
        if (sampleData) {
            console.log(`Scrip Count: ${sampleData.length}`);
            console.log(`Sample Item:`, JSON.stringify(sampleData[0], null, 2));
        }
    }
}

runBenchmark(5);
