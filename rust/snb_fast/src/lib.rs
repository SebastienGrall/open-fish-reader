//! Décodage rapide des images Sysipap (fichiers SNB) pour Open Fish Reader.
//!
//! Même algorithme que `open_fish_reader/sysipap/snb_decoder.py`, qui reste la
//! référence (et le secours quand ce module n'est pas compilé) : JPEG de base
//! sans en-têtes, 256 × 256 en niveaux de gris, tables de Huffman standard
//! (annexe K), pas d'octets de bourrage, prédiction du DC remise à zéro au
//! début de chaque rangée de 32 blocs. Les bits au-delà de la fin du flux
//! valent zéro ; un code invalide arrête le décodage de l'image.

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyBytes;
use std::sync::OnceLock;

const FRAME_SIZE: usize = 256;
const BLOCKS_PER_ROW: usize = FRAME_SIZE / 8;
const BLOCK_COUNT: usize = BLOCKS_PER_ROW * BLOCKS_PER_ROW;

const ZIGZAG: [usize; 64] = [
    0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5, 12, 19, 26, 33, 40, 48, 41, 34, 27,
    20, 13, 6, 7, 14, 21, 28, 35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51, 58,
    59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63,
];
const DC_BITS: [u8; 16] = [0, 1, 5, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0];
const DC_VALUES: [u8; 12] = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11];
const AC_BITS: [u8; 16] = [0, 2, 1, 3, 3, 2, 4, 3, 5, 5, 4, 4, 0, 0, 1, 0x7D];
const AC_VALUES: [u8; 162] = [
    0x01, 0x02, 0x03, 0x00, 0x04, 0x11, 0x05, 0x12, 0x21, 0x31, 0x41, 0x06, 0x13, 0x51, 0x61,
    0x07, 0x22, 0x71, 0x14, 0x32, 0x81, 0x91, 0xa1, 0x08, 0x23, 0x42, 0xb1, 0xc1, 0x15, 0x52,
    0xd1, 0xf0, 0x24, 0x33, 0x62, 0x72, 0x82, 0x09, 0x0a, 0x16, 0x17, 0x18, 0x19, 0x1a, 0x25,
    0x26, 0x27, 0x28, 0x29, 0x2a, 0x34, 0x35, 0x36, 0x37, 0x38, 0x39, 0x3a, 0x43, 0x44, 0x45,
    0x46, 0x47, 0x48, 0x49, 0x4a, 0x53, 0x54, 0x55, 0x56, 0x57, 0x58, 0x59, 0x5a, 0x63, 0x64,
    0x65, 0x66, 0x67, 0x68, 0x69, 0x6a, 0x73, 0x74, 0x75, 0x76, 0x77, 0x78, 0x79, 0x7a, 0x83,
    0x84, 0x85, 0x86, 0x87, 0x88, 0x89, 0x8a, 0x92, 0x93, 0x94, 0x95, 0x96, 0x97, 0x98, 0x99,
    0x9a, 0xa2, 0xa3, 0xa4, 0xa5, 0xa6, 0xa7, 0xa8, 0xa9, 0xaa, 0xb2, 0xb3, 0xb4, 0xb5, 0xb6,
    0xb7, 0xb8, 0xb9, 0xba, 0xc2, 0xc3, 0xc4, 0xc5, 0xc6, 0xc7, 0xc8, 0xc9, 0xca, 0xd2, 0xd3,
    0xd4, 0xd5, 0xd6, 0xd7, 0xd8, 0xd9, 0xda, 0xe1, 0xe2, 0xe3, 0xe4, 0xe5, 0xe6, 0xe7, 0xe8,
    0xe9, 0xea, 0xf1, 0xf2, 0xf3, 0xf4, 0xf5, 0xf6, 0xf7, 0xf8, 0xf9, 0xfa,
];
const END_OF_BLOCK: u8 = 0x00;
const ZERO_RUN: u8 = 0xF0;

/// Code de Huffman commençant par un préfixe de 16 bits : symbole, longueur du
/// code et nombre de bits supplémentaires (longueur nulle : code invalide).
#[derive(Clone, Copy, Default)]
struct Entry {
    symbol: u8,
    length: u8,
    size: u8,
}

struct Tables {
    dc: Vec<Entry>,
    ac: Vec<Entry>,
    idct: [[f64; 8]; 8],
}

fn lookup(bits: &[u8; 16], values: &[u8], is_dc: bool) -> Vec<Entry> {
    let mut table = vec![Entry::default(); 1 << 16];
    let mut code: usize = 0;
    let mut position = 0;
    for length in 1..=16usize {
        for _ in 0..bits[length - 1] {
            let symbol = values[position];
            let size = if is_dc { symbol } else { symbol & 15 };
            let start = code << (16 - length);
            let stop = (code + 1) << (16 - length);
            for entry in &mut table[start..stop] {
                *entry = Entry { symbol, length: length as u8, size };
            }
            position += 1;
            code += 1;
        }
        code <<= 1;
    }
    table
}

fn tables() -> &'static Tables {
    static TABLES: OnceLock<Tables> = OnceLock::new();
    TABLES.get_or_init(|| {
        let mut idct = [[0.0; 8]; 8];
        for (u, row) in idct.iter_mut().enumerate() {
            let scale = (if u == 0 { 1.0f64 } else { 2.0 } / 8.0).sqrt();
            for (x, value) in row.iter_mut().enumerate() {
                *value = scale
                    * (((2 * x + 1) * u) as f64 * std::f64::consts::PI / 16.0).cos();
            }
        }
        Tables {
            dc: lookup(&DC_BITS, &DC_VALUES, true),
            ac: lookup(&AC_BITS, &AC_VALUES, false),
            idct,
        }
    })
}

/// Les 32 bits du flux à partir d'une position de bit (zéros au-delà de la fin).
#[inline(always)]
fn peek32(scan: &[u8], position: usize) -> u32 {
    let byte = position >> 3;
    let mut window: u64 = 0;
    for offset in 0..5 {
        window = (window << 8) | u64::from(*scan.get(byte + offset).unwrap_or(&0));
    }
    (window >> (8 - (position & 7))) as u32
}

/// Valeur signée d'un code supplémentaire de `size` bits.
#[inline(always)]
fn extend(extra: u32, size: u8) -> i32 {
    if size == 0 {
        return 0;
    }
    let extra = extra as i32;
    if extra < (1 << (size - 1)) {
        extra - (1 << size) + 1
    } else {
        extra
    }
}

/// Symbole, valeur signée et nombre total de bits (0 : code invalide).
#[inline(always)]
fn read_symbol(table: &[Entry], scan: &[u8], position: usize) -> (u8, i32, usize) {
    let next = peek32(scan, position);
    let entry = table[(next >> 16) as usize];
    if entry.length == 0 {
        return (0, 0, 0);
    }
    let total = u32::from(entry.length) + u32::from(entry.size);
    let extra = if entry.size == 0 {
        0
    } else {
        (next >> (32 - total)) & ((1u32 << entry.size) - 1)
    };
    (entry.symbol, extend(extra, entry.size), total as usize)
}

/// Coefficients quantifiés (1024 blocs × 64, ordre naturel), DC déjà cumulés.
fn coefficients(scan: &[u8]) -> Vec<i32> {
    let tables = tables();
    let bit_count = scan.len() * 8;
    let mut result = vec![0i32; BLOCK_COUNT * 64];
    let mut position = 0usize;
    for block in 0..BLOCK_COUNT {
        if position >= bit_count {
            break;
        }
        let (_, dc, total) = read_symbol(&tables.dc, scan, position);
        if total == 0 {
            break;
        }
        let base = block * 64;
        result[base] = dc;
        position += total;
        let mut index = 1usize;
        while index < 64 && position < bit_count {
            let (symbol, value, total) = read_symbol(&tables.ac, scan, position);
            if symbol == END_OF_BLOCK {
                // Fin de bloc ; un code invalide (total nul) arrête l'image.
                position += if total == 0 { bit_count } else { total };
                break;
            }
            if symbol == ZERO_RUN {
                index += 16;
            } else {
                index += usize::from(symbol >> 4);
                if index < 64 {
                    result[base + ZIGZAG[index]] = value;
                }
                index += 1;
            }
            position += total;
        }
    }
    // Prédiction du DC remise à zéro au début de chaque rangée de blocs.
    for row in 0..BLOCKS_PER_ROW {
        let mut sum = 0i32;
        for column in 0..BLOCKS_PER_ROW {
            let base = (row * BLOCKS_PER_ROW + column) * 64;
            sum = sum.wrapping_add(result[base]);
            result[base] = sum;
        }
    }
    result
}

/// Image 256 × 256 (uint8, ligne par ligne) : quantification inverse, IDCT
/// orthonormée (C.T @ B @ C), décalage de 128, arrondi au pair le plus proche.
fn frame(scan: &[u8], quantization: &[f64; 64]) -> Vec<u8> {
    let c = &tables().idct;
    let coefficients = coefficients(scan);
    let mut pixels = vec![0u8; FRAME_SIZE * FRAME_SIZE];
    for block in 0..BLOCK_COUNT {
        let base = block * 64;
        let mut b = [[0.0f64; 8]; 8];
        for u in 0..8 {
            for v in 0..8 {
                b[u][v] = f64::from(coefficients[base + u * 8 + v]) * quantization[u * 8 + v];
            }
        }
        // left[x][v] = Σu C[u][x] · B[u][v]
        let mut left = [[0.0f64; 8]; 8];
        for x in 0..8 {
            for v in 0..8 {
                let mut sum = 0.0;
                for u in 0..8 {
                    sum += c[u][x] * b[u][v];
                }
                left[x][v] = sum;
            }
        }
        let top = (block / BLOCKS_PER_ROW) * 8;
        let start = (block % BLOCKS_PER_ROW) * 8;
        for x in 0..8 {
            for y in 0..8 {
                let mut sum = 0.0;
                for v in 0..8 {
                    sum += left[x][v] * c[v][y];
                }
                let value = (sum + 128.0).round_ties_even().clamp(0.0, 255.0);
                pixels[(top + x) * FRAME_SIZE + start + y] = value as u8;
            }
        }
    }
    pixels
}

/// Coefficients d'une image : 1024 × 64 entiers 32 bits (petit-boutiste).
#[pyfunction]
fn decode_coefficients<'py>(py: Python<'py>, scan: &[u8]) -> Bound<'py, PyBytes> {
    let values = py.detach(|| coefficients(scan));
    let bytes: Vec<u8> = values.iter().flat_map(|value| value.to_le_bytes()).collect();
    PyBytes::new(py, &bytes)
}

/// Image 256 × 256 en niveaux de gris (65 536 octets).
#[pyfunction]
fn decode_frame<'py>(
    py: Python<'py>,
    scan: &[u8],
    quantization: Vec<f64>,
) -> PyResult<Bound<'py, PyBytes>> {
    let table: [f64; 64] = quantization
        .try_into()
        .map_err(|_| PyValueError::new_err("la table de quantification doit avoir 64 valeurs"))?;
    let pixels = py.detach(|| frame(scan, &table));
    Ok(PyBytes::new(py, &pixels))
}

#[pymodule]
fn ofr_snb_fast(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(decode_coefficients, module)?)?;
    module.add_function(wrap_pyfunction!(decode_frame, module)?)?;
    Ok(())
}
