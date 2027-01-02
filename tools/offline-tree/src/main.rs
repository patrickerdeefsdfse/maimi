//! Offline experiment only. The release path continues to use the Python verifier.
use sha2::{Digest, Sha256};
use std::{
    env,
    fs::{self, File, Metadata, OpenOptions},
    io::{self, Read},
    path::{Component, Path},
    process::ExitCode,
};
const AREAS: [&str; 6] = [
    ".hr-authorized-v1",
    ".hr-access-v1",
    ".ce-board-v1",
    ".maimi-library-v1",
    ".materials-access",
    ".heatsink-v1",
];
const HEADER: &[u8] = b"maimi-object-tree/v1\n";
fn invalid() -> io::Error {
    io::Error::from(io::ErrorKind::InvalidData)
}
fn check(ok: bool) -> io::Result<()> {
    if ok {
        Ok(())
    } else {
        Err(invalid())
    }
}

#[cfg(windows)]
mod platform {
    use super::*;
    use std::os::windows::{
        fs::{MetadataExt, OpenOptionsExt},
        io::AsRawHandle,
    };
    use windows_sys::Win32::Storage::FileSystem::{
        GetDriveTypeW, GetFileInformationByHandle, BY_HANDLE_FILE_INFORMATION,
        FILE_ATTRIBUTE_REPARSE_POINT, FILE_FLAG_BACKUP_SEMANTICS, FILE_FLAG_OPEN_REPARSE_POINT,
        FILE_SHARE_READ,
    };
    pub fn local(p: &Path) -> io::Result<()> {
        let Some(Component::Prefix(prefix)) = p.components().next() else {
            return Err(invalid());
        };
        let letter = match prefix.kind() {
            std::path::Prefix::Disk(letter) | std::path::Prefix::VerbatimDisk(letter) => letter,
            _ => return Err(invalid()),
        };
        let root = [letter as u16, 58, 92, 0];
        // SAFETY: root is a NUL-terminated UTF-16 drive path. Accept fixed disks only.
        check(unsafe { GetDriveTypeW(root.as_ptr()) } == 3)
    }
    pub fn plain(m: &Metadata) -> bool {
        m.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT == 0
    }
    pub fn open(path: &Path) -> io::Result<File> {
        OpenOptions::new()
            .read(true)
            .share_mode(FILE_SHARE_READ)
            .custom_flags(FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT)
            .open(path)
    }
    pub fn stamp(file: &File) -> io::Result<(u64, u64, u64, u64, u32)> {
        let mut info = BY_HANDLE_FILE_INFORMATION::default();
        // SAFETY: the borrowed handle stays open and the output points at an initialized struct.
        if unsafe { GetFileInformationByHandle(file.as_raw_handle(), &mut info) } == 0 {
            return Err(io::Error::last_os_error());
        }
        check(info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT == 0)?;
        let pair = |high: u32, low: u32| ((high as u64) << 32) | low as u64;
        Ok((
            info.dwVolumeSerialNumber as u64,
            pair(info.nFileIndexHigh, info.nFileIndexLow),
            pair(info.nFileSizeHigh, info.nFileSizeLow),
            pair(
                info.ftLastWriteTime.dwHighDateTime,
                info.ftLastWriteTime.dwLowDateTime,
            ),
            info.dwFileAttributes,
        ))
    }
}
#[cfg(unix)]
mod platform {
    use super::*;
    use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
    pub fn local(p: &Path) -> io::Result<()> {
        check(!p.starts_with("/mnt/maimi-objects") && !p.starts_with("/data/maimi-production/nas"))
    }
    pub fn plain(m: &Metadata) -> bool {
        !m.file_type().is_symlink()
    }
    pub fn open(path: &Path) -> io::Result<File> {
        OpenOptions::new()
            .read(true)
            .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
            .open(path)
    }
    pub fn stamp(file: &File) -> io::Result<(u64, u64, u64, i64, i64, i64, i64, u32)> {
        let m = file.metadata()?;
        Ok((
            m.dev(),
            m.ino(),
            m.size(),
            m.mtime(),
            m.mtime_nsec(),
            m.ctime(),
            m.ctime_nsec(),
            m.mode(),
        ))
    }
}
use platform::*;

fn guard_root(root: &Path) -> io::Result<u64> {
    check(root.is_absolute() && root.parent().is_some())?;
    // Refuse traversal components before performing *any* filesystem access.
    check(
        root.components()
            .all(|c| !matches!(c, Component::ParentDir)),
    )?;
    local(root)?;
    let mut root_device = None;
    for ancestor in root.ancestors().collect::<Vec<_>>().into_iter().rev() {
        let m = fs::symlink_metadata(ancestor)?;
        check(plain(&m) && m.is_dir())?;
        // Open without following symlinks; anchor single-filesystem enforcement
        // to the target root itself so separate mounts (/tmp, /data) work.
        let id = stamp(&open(ancestor)?)?.0;
        root_device = Some(id);
    }
    root_device.ok_or_else(invalid)
}

struct Tree {
    hash: Sha256,
    dirs: u64,
    files: u64,
    bytes: u64,
    covered: [bool; 6],
    device: u64,
    buffer: Vec<u8>,
}
impl Tree {
    fn inventory(root: &Path) -> io::Result<Self> {
        let mut tree = Tree {
            hash: Sha256::new_with_prefix(HEADER),
            dirs: 0,
            files: 0,
            bytes: 0,
            covered: [false; 6],
            device: guard_root(root)?,
            buffer: vec![0; 1 << 20],
        };
        tree.visit(root, ".", 0)?;
        check(tree.covered.iter().all(|ok| *ok))?;
        Ok(tree)
    }
    fn visit(&mut self, path: &Path, key: &str, depth: u32) -> io::Result<()> {
        check(depth <= 128)?;
        let m = fs::symlink_metadata(path)?;
        check(plain(&m) && (m.is_dir() || m.is_file()))?;
        let mut handle = open(path)?;
        let before = stamp(&handle)?;
        let actual = handle.metadata()?;
        check(
            before.0 == self.device
                && plain(&actual)
                && actual.is_dir() == m.is_dir()
                && actual.is_file() == m.is_file()
                && actual.modified()? == m.modified()?
                && actual.len() == m.len(),
        )?;
        self.hash.update((key.len() as u64).to_be_bytes());
        self.hash.update(key.as_bytes());
        if m.is_dir() {
            self.dirs += 1;
            self.hash.update(b"d");
            let mut names = fs::read_dir(path)?
                .map(|entry| entry?.file_name().into_string().map_err(|_| invalid()))
                .collect::<io::Result<Vec<_>>>()?;
            names.sort_unstable();
            for name in names {
                let child = if depth == 0 {
                    name.clone()
                } else {
                    format!("{key}/{name}")
                };
                self.visit(&path.join(name), &child, depth + 1)?;
            }
        } else {
            let mut digest = Sha256::new();
            let mut count = 0u64;
            loop {
                let n = handle.read(&mut self.buffer)?;
                if n == 0 {
                    break;
                }
                count = count.checked_add(n as u64).ok_or_else(invalid)?;
                check(count <= m.len())?;
                digest.update(&self.buffer[..n]);
            }
            check(count == m.len())?;
            self.hash.update(b"f");
            self.hash.update(count.to_be_bytes());
            self.hash.update(digest.finalize());
            self.files += 1;
            self.bytes = self.bytes.checked_add(count).ok_or_else(invalid)?;
            if count > 0 {
                if let Some((top, _)) = key.split_once('/') {
                    if let Some(pos) = AREAS.iter().position(|area| *area == top) {
                        self.covered[pos] = true
                    }
                }
            }
        }
        check(before == stamp(&handle)? && before == stamp(&open(path)?)?)
    }
    fn result(self) -> String {
        format!(
            r#"{{"schema":"maimi-object-tree/v1","sha256":"{:x}","directories":{},"files":{},"bytes":{},"required_areas":{}}}"#,
            self.hash.finalize(),
            self.dirs,
            self.files,
            self.bytes,
            self.covered.len()
        )
    }
}

fn main() -> ExitCode {
    let args = env::args_os().collect::<Vec<_>>();
    if args.len() != 3 || args[1] != "--offline" {
        eprintln!("usage: maimi-offline-tree --offline ABSOLUTE_FIXTURE_DIRECTORY");
        return ExitCode::from(2);
    }
    match Tree::inventory(Path::new(&args[2])) {
        Ok(tree) => {
            println!("{}", tree.result());
            ExitCode::SUCCESS
        }
        Err(_) => {
            println!(r#"{{"check":"inventory","status":"unverified"}}"#);
            ExitCode::from(2)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn reject_relative_and_root() {
        assert!(guard_root(Path::new("..")).is_err());
        assert!(guard_root(env::current_dir().unwrap().ancestors().last().unwrap()).is_err());
    }
    #[test]
    fn reject_live() {
        for p in ["/mnt/maimi-objects", "/data/maimi-production/nas/testing"] {
            assert!(local(Path::new(p)).is_err());
        }
    }
}
