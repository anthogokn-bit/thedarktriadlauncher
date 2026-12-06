use std::fs;
use std::env;
use std::path::Path;

fn main() {
    tauri_build::build();
    compress_ddm_files();
    stub_steamkit2_files();
}

fn compress_ddm_files() {
    let src_dir = Path::new("DepotDownloaderModFork/DepotDownloaderMod-master/DepotDownloader/bin/Release/net9.0");
    let out_dir = Path::new("DepotDownloaderMod/compressed");
    let release_profile = env::var("PROFILE")
        .map(|profile| profile.starts_with("release"))
        .unwrap_or(false);

    let files = [
        "DepotDownloaderMod.exe",
        "DepotDownloaderMod.dll",
        "DepotDownloaderMod.deps.json",
        "DepotDownloaderMod.runtimeconfig.json",
        "SteamKit2.dll",
        "protobuf-net.Core.dll",
        "protobuf-net.dll",
        "QRCoder.dll",
        "System.IO.Hashing.dll",
        "ZstdSharp.dll",
        "LICENSE",
    ];

    // Developer/debug builds may still use stubs, but a production release must
    // never succeed without the real DDM payload again.
    if !src_dir.exists() {
        if release_profile {
            panic!("DDM release output missing at {}. Run dotnet build -c Release first.", src_dir.display());
        }
        println!("cargo:warning=DDM source not found at {}, creating debug stubs.", src_dir.display());
        fs::create_dir_all(out_dir).ok();
        for name in &files {
            let stub = out_dir.join(format!("{}.zst", name));
            if !stub.exists() {
                let _ = fs::write(&stub, b"");
            }
        }
        return;
    }

    fs::create_dir_all(out_dir).expect("failed to create DepotDownloaderMod/compressed");

    for name in &files {
        let src = src_dir.join(name);
        let dst = out_dir.join(format!("{}.zst", name));

        if !src.exists() {
            if release_profile {
                panic!("required DDM release file missing: {}", src.display());
            }
            println!("cargo:warning=DDM file missing: {}, skipping", src.display());
            continue;
        }

        let needs_update = dst.metadata().map(|m| m.len() == 0).unwrap_or(true)
            || dst
                .metadata()
                .and_then(|d| d.modified())
                .ok()
                .zip(src.metadata().and_then(|s| s.modified()).ok())
                .map(|(dst_time, src_time)| src_time > dst_time)
                .unwrap_or(true);

        if needs_update {
            let raw = fs::read(&src)
                .unwrap_or_else(|e| panic!("failed to read {}: {}", src.display(), e));
            let compressed = zstd::encode_all(raw.as_slice(), 19)
                .unwrap_or_else(|e| panic!("failed to compress {}: {}", name, e));
            fs::write(&dst, &compressed)
                .unwrap_or_else(|e| panic!("failed to write {}: {}", dst.display(), e));
            println!("cargo:warning=Compressed {} ({} -> {} bytes)", name, raw.len(), compressed.len());
        }

        if dst.metadata().map(|m| m.len()).unwrap_or(0) == 0 {
            panic!("compressed DDM payload is empty: {}", dst.display());
        }

        println!("cargo:rerun-if-changed={}", src.display());
    }

    println!("cargo:rerun-if-changed=DepotDownloaderModFork/DepotDownloaderMod-master/DepotDownloader/DepotDownloaderMod.csproj");
}

fn stub_steamkit2_files() {
    let src_dir = Path::new("tools/steamkit2_downloader/bin/Release/net9.0-windows");
    if src_dir.exists() {
        return;
    }
    println!("cargo:warning=SteamKit2 downloader binaries not found, creating stubs.");
    fs::create_dir_all(src_dir).ok();
    let files = [
        "TheDarkTides-SteamKit2-Downloader.exe",
        "TheDarkTides-SteamKit2-Downloader.dll",
        "TheDarkTides-SteamKit2-Downloader.deps.json",
        "TheDarkTides-SteamKit2-Downloader.runtimeconfig.json",
        "SteamKit2.dll",
        "protobuf-net.Core.dll",
        "protobuf-net.dll",
        "QRCoder.dll",
        "System.IO.Hashing.dll",
        "System.Security.Cryptography.ProtectedData.dll",
        "ZstdSharp.dll",
    ];
    for name in &files {
        let p = src_dir.join(name);
        if !p.exists() {
            let _ = fs::write(&p, b"");
        }
    }
}
