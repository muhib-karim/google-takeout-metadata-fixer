//! Native Rust accelerator for google-takeout-metadata-fixer.

pub mod matcher;
pub mod scanner;

#[cfg(feature = "extension-module")]
mod py_bindings {
    use crate::matcher;
    use crate::scanner;
    use pyo3::exceptions::PyOSError;
    use pyo3::intern;
    use pyo3::prelude::*;
    use pyo3::types::{PyDict, PyList};
    use serde_json::Value;
    use std::collections::HashMap;
    use std::path::Path;

    fn json_to_py<'py>(py: Python<'py>, val: &Value) -> PyResult<PyObject> {
        match val {
            Value::Null => Ok(py.None()),
            Value::Bool(b) => Ok(b.into_pyobject(py)?.to_owned().into_any().unbind()),
            Value::Number(n) => {
                if let Some(i) = n.as_i64() {
                    Ok(i.into_pyobject(py)?.into_any().unbind())
                } else if let Some(u) = n.as_u64() {
                    Ok(u.into_pyobject(py)?.into_any().unbind())
                } else if let Some(f) = n.as_f64() {
                    Ok(f.into_pyobject(py)?.into_any().unbind())
                } else {
                    Ok(py.None())
                }
            }
            Value::String(s) => Ok(s.into_pyobject(py)?.into_any().unbind()),
            Value::Array(arr) => {
                let lst = PyList::empty(py);
                for item in arr {
                    lst.append(json_to_py(py, item)?)?;
                }
                Ok(lst.into_any().unbind())
            }
            Value::Object(map) => {
                let d = PyDict::new(py);
                for (k, v) in map {
                    d.set_item(k, json_to_py(py, v)?)?;
                }
                Ok(d.into_any().unbind())
            }
        }
    }

    #[pyfunction]
    #[pyo3(signature = (entries, titles, borrow=true))]
    fn resolve_all_sidecars(
        py: Python<'_>,
        entries: Vec<String>,
        titles: HashMap<String, String>,
        borrow: bool,
    ) -> HashMap<String, String> {
        py.allow_threads(|| matcher::resolve_all(&entries, &titles, borrow))
    }

    #[pyfunction]
    #[pyo3(signature = (media, sidecars, titles, borrow=true))]
    fn resolve_directory_sidecars(
        media: Vec<String>,
        sidecars: Vec<String>,
        titles: HashMap<String, String>,
        borrow: bool,
    ) -> HashMap<String, String> {
        matcher::resolve_single_dir(&media, &sidecars, &titles, borrow)
    }

    #[pyfunction]
    #[pyo3(signature = (root, recursive=false))]
    fn walk_media_dir(
        py: Python<'_>,
        root: &str,
        recursive: bool,
    ) -> PyResult<Vec<(String, String, u64)>> {
        py.allow_threads(|| scanner::walk_media_dir(Path::new(root), recursive))
            .map_err(PyOSError::new_err)
    }

    #[pyfunction]
    fn scan_content_suffixes(py: Python<'_>, paths: Vec<String>) -> Vec<Option<String>> {
        py.allow_threads(|| {
            scanner::scan_content_suffixes(&paths)
                .into_iter()
                .map(|opt| opt.map(str::to_string))
                .collect()
        })
    }

    #[pyfunction]
    fn parse_central_directory<'py>(
        py: Python<'py>,
        cd_data: &[u8],
    ) -> PyResult<Bound<'py, PyList>> {
        let entries = scanner::parse_central_directory(cd_data);
        let out = PyList::empty(py);
        for e in entries {
            let d = PyDict::new(py);
            d.set_item(intern!(py, "name"), e.name)?;
            d.set_item(intern!(py, "local_offset"), e.local_offset)?;
            d.set_item(intern!(py, "comp_size"), e.comp_size)?;
            d.set_item(intern!(py, "uncomp_size"), e.uncomp_size)?;
            d.set_item(intern!(py, "method"), e.method)?;
            d.set_item(intern!(py, "name_len"), e.name_len)?;
            out.append(d)?;
        }
        Ok(out)
    }

    type ZipListingAndDict<'py> = (Vec<(u64, String)>, Bound<'py, PyDict>);

    #[pyfunction]
    fn read_local_zip_sidecars<'py>(
        py: Python<'py>,
        zip_path: &str,
    ) -> PyResult<ZipListingAndDict<'py>> {
        let (entries, parsed) = py
            .allow_threads(|| scanner::read_local_zip_listing_and_sidecars(Path::new(zip_path)))
            .map_err(PyOSError::new_err)?;
        let out = PyDict::new(py);
        for (name, val) in parsed {
            out.set_item(name, json_to_py(py, &val)?)?;
        }
        Ok((entries, out))
    }

    #[pyfunction]
    fn scan_jpeg_png_exif_dates(
        py: Python<'_>,
        paths: Vec<String>,
    ) -> Vec<(String, Option<String>)> {
        py.allow_threads(|| scanner::scan_jpeg_png_exif_dates(&paths))
    }

    #[pyfunction]
    fn deduplicate_sha256(py: Python<'_>, paths: Vec<String>) -> Vec<Vec<String>> {
        py.allow_threads(|| scanner::deduplicate_sha256(&paths))
    }

    #[pymodule]
    fn takeout_fast(m: &Bound<'_, PyModule>) -> PyResult<()> {
        m.add_function(wrap_pyfunction!(resolve_all_sidecars, m)?)?;
        m.add_function(wrap_pyfunction!(resolve_directory_sidecars, m)?)?;
        m.add_function(wrap_pyfunction!(walk_media_dir, m)?)?;
        m.add_function(wrap_pyfunction!(scan_content_suffixes, m)?)?;
        m.add_function(wrap_pyfunction!(parse_central_directory, m)?)?;
        m.add_function(wrap_pyfunction!(read_local_zip_sidecars, m)?)?;
        m.add_function(wrap_pyfunction!(scan_jpeg_png_exif_dates, m)?)?;
        m.add_function(wrap_pyfunction!(deduplicate_sha256, m)?)?;
        Ok(())
    }
}
