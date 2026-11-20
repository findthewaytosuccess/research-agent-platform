function predict(train, x) {
    const count = Math.min(5, train.length);
    const single = [];
    const averaged = [];
    for (const query of x) {
        const closest = [];
        for (const [feature, response] of train) {
            const distance = Math.abs(feature - query);
            // Visit in input order. An equal-distance candidate follows every earlier tie.
            let position = closest.length;
            while (position > 0 && closest[position - 1].distance > distance) position--;
            if (position < count) {
                closest.splice(position, 0, { distance, response });
                if (closest.length > count) closest.pop();
            }
        }
        single.push(closest[0].response);
        averaged.push(closest.reduce((sum, row) => sum + row.response / count, 0));
    }
    return { knn_1: single, knn_5: averaged };
}

module.exports = { predict };
