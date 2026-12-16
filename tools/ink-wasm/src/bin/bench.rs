//! Native timing of the same port: `bench <raw> <width> <height> <channels> <marks 0|1> <runs>`.
//! Prints the median milliseconds of `runs` timed calls after one warm-up.
use std::time::Instant;

fn main() {
    let a: Vec<String> = std::env::args().collect();
    let data = std::fs::read(&a[1]).expect("raw pixels");
    let n = |i: usize| a[i].parse::<usize>().unwrap();
    let (w, h, ch, marks, runs) = (n(2), n(3), n(4), n(5) != 0, n(6));
    let first = ink_wasm::clean_pixels(&data, w, h, ch, marks);
    let mut times: Vec<f64> = (0..runs).map(|_| {
        let t = Instant::now();
        std::hint::black_box(ink_wasm::clean_pixels(std::hint::black_box(&data), w, h, ch, marks).ok());
        t.elapsed().as_secs_f64() * 1000.0
    }).collect();
    times.sort_by(|p, q| p.partial_cmp(q).unwrap());
    println!("{{\"ms\":{},\"json\":{}}}", times[times.len() / 2], first.map(|c| ink_wasm::geometry_json(&c)).unwrap_or_else(|e| format!("{{\"error\":\"{}\"}}", e)));
}
