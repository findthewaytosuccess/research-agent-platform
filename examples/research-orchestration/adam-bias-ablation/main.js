function moments(train, column) {
    // Center relative to the first point to preserve small variations on large offsets.
    const reference = train[0][column];
    let meanDelta = 0;
    for (const row of train) meanDelta += (row[column] - reference) / train.length;
    const center = value => (value - reference) - meanDelta;
    let variance = 0;
    for (const row of train) variance += center(row[column]) ** 2 / train.length;
    return { center, reference, meanDelta, scale: Math.sqrt(variance) || 1 };
}

function fitSlope(meanSquares, meanCross, corrected) {
    let weight = 0;
    let first = 0;
    let second = 0;
    for (let step = 1; step <= 32; step++) {
        const gradient = meanSquares * weight - meanCross;
        first = 0.9 * first + 0.1 * gradient;
        second = 0.999 * second + 0.001 * gradient ** 2;
        const numerator = corrected ? first / (1 - 0.9 ** step) : first;
        const variance = corrected ? second / (1 - 0.999 ** step) : second;
        weight -= 0.02 * numerator / (Math.sqrt(variance) + 1e-8);
    }
    return weight;
}

function predict(train, x) {
    const feature = moments(train, 0);
    const response = moments(train, 1);
    let meanSquares = 0;
    let meanCross = 0;
    for (const [xi, yi] of train) {
        const z = feature.center(xi) / feature.scale;
        const u = response.center(yi) / response.scale;
        meanSquares += z * z / train.length;
        meanCross += z * u / train.length;
    }
    function forecast(corrected) {
        const slope = fitSlope(meanSquares, meanCross, corrected);
        return x.map(xi => response.reference + (response.meanDelta +
            response.scale * slope * (feature.center(xi) / feature.scale)));
    }
    return { adam_corrected: forecast(true), adam_uncorrected: forecast(false) };
}

module.exports = { predict };
