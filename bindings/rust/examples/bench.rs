use std::fs;
use std::hint::black_box;
use std::process::ExitCode;
use std::time::Instant;

use ratjson::Library;

fn usage() {
    eprintln!("Usage: ratjson_bench <file> [--iters N] [--mode validate|parse|fmt]");
}

fn median_nanos(samples: &mut [u128]) -> f64 {
    samples.sort_unstable();
    let n = samples.len();
    if n == 0 {
        return 0.0;
    }
    if n % 2 == 1 {
        samples[n / 2] as f64
    } else {
        (samples[n / 2 - 1] as f64 + samples[n / 2] as f64) * 0.5
    }
}

fn run() -> Result<(), (ExitCode, String)> {
    let mut args = std::env::args().skip(1);
    let mut file_path: Option<String> = None;
    let mut iters: usize = 20;
    let mut mode = "validate".to_owned();

    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--iters" => {
                let val = args
                    .next()
                    .ok_or_else(|| (ExitCode::from(2), "missing value for --iters".to_owned()))?;
                iters = val
                    .parse::<usize>()
                    .ok()
                    .filter(|&n| n > 0)
                    .ok_or_else(|| (ExitCode::from(2), format!("invalid --iters value: {val}")))?;
            }
            "--mode" => {
                let val = args
                    .next()
                    .ok_or_else(|| (ExitCode::from(2), "missing value for --mode".to_owned()))?;
                if !matches!(val.as_str(), "validate" | "parse" | "fmt") {
                    return Err((ExitCode::from(2), format!("invalid --mode value: {val}")));
                }
                mode = val;
            }
            "-h" | "--help" => {
                usage();
                return Ok(());
            }
            _ if arg.starts_with('-') => {
                return Err((ExitCode::from(2), format!("unknown flag: {arg}")));
            }
            _ => {
                if file_path.is_some() {
                    return Err((ExitCode::from(2), format!("unexpected argument: {arg}")));
                }
                file_path = Some(arg);
            }
        }
    }

    let path = file_path.ok_or_else(|| (ExitCode::from(2), "missing <file> argument".to_owned()))?;
    let data = fs::read(&path)
        .map_err(|e| (ExitCode::from(1), format!("failed to read {path}: {e}")))?;
    let lib = Library::open_default()
        .map_err(|e| (ExitCode::from(1), format!("failed to load libratjson.so: {e}")))?;

    let mut samples = Vec::with_capacity(iters);
    let mut node_count: usize = 0;

    match mode.as_str() {
        "validate" => {
            lib.validate(&data)
                .map_err(|e| (ExitCode::from(1), e.to_string()))?;
            for _ in 0..iters {
                let t0 = Instant::now();
                let res = lib.validate(black_box(&data));
                let elapsed = t0.elapsed().as_nanos();
                res.map_err(|e| (ExitCode::from(1), e.to_string()))?;
                samples.push(elapsed);
            }
        }
        "parse" => {
            let warm = lib
                .parse(&data)
                .map_err(|e| (ExitCode::from(1), e.to_string()))?;
            node_count = warm.node_count();
            drop(warm);
            for _ in 0..iters {
                let t0 = Instant::now();
                let doc = lib
                    .parse(black_box(&data))
                    .map_err(|e| (ExitCode::from(1), e.to_string()))?;
                let count = black_box(doc.node_count());
                drop(doc);
                samples.push(t0.elapsed().as_nanos());
                node_count = count;
            }
        }
        "fmt" => {
            let doc = lib
                .parse(&data)
                .map_err(|e| (ExitCode::from(1), e.to_string()))?;
            node_count = doc.node_count();
            let warm = doc
                .format(0, 0)
                .map_err(|e| (ExitCode::from(1), e.to_string()))?;
            black_box(warm.len());
            drop(warm);
            for _ in 0..iters {
                let t0 = Instant::now();
                let out = doc
                    .format(0, 0)
                    .map_err(|e| (ExitCode::from(1), e.to_string()))?;
                black_box(out.len());
                drop(out);
                samples.push(t0.elapsed().as_nanos());
            }
        }
        _ => unreachable!(),
    }

    let total_ns: u128 = samples.iter().sum();
    let total_ms = total_ns as f64 / 1_000_000.0;
    let median_ms = median_nanos(&mut samples) / 1_000_000.0;
    let throughput_mb_s = if median_ms > 0.0 {
        (data.len() as f64 / 1_000_000.0) / (median_ms / 1_000.0)
    } else {
        0.0
    };

    println!(
        "{{\"mode\":\"{mode}\",\"bytes\":{},\"iters\":{iters},\"total_ms\":{total_ms:.4},\"median_ms\":{median_ms:.4},\"throughput_mb_s\":{throughput_mb_s:.2},\"node_count\":{node_count}}}",
        data.len()
    );
    Ok(())
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err((code, msg)) => {
            eprintln!("{msg}");
            if code == ExitCode::from(2) {
                usage();
            }
            code
        }
    }
}
