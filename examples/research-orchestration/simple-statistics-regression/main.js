const linearRegression = require('./linear_regression');

function predict(train, x) {
    const reference = train[0][0];
    const shifted = train.map(([feature, response]) => [feature - reference, response]);
    const sameFeature = shifted.every(([feature]) => feature === 0);
    const fit = sameFeature
        ? { m: 0, b: train.reduce((s, row) => s + row[1] / train.length, 0) }
        : linearRegression(shifted);

    const scale = train.reduce((s, row) => Math.max(s, Math.abs(row[0])), 0) || 1;
    let cross = 0;
    let squares = 0;
    for (const [feature, response] of train) {
        const scaled = feature / scale;
        cross += scaled * response;
        squares += scaled * scaled;
    }
    const originSlope = squares === 0 ? 0 : cross / squares;
    return {
        ols_intercept: x.map(feature => fit.b + fit.m * (feature - reference)),
        ols_origin: x.map(feature => originSlope * (feature / scale))
    };
}

module.exports = { predict };
