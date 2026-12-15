//! The crate ports the ci-enforcement prose checker to Rust.
//!
//! Python stays the source of truth. The doc comment of a module names the Python file and
//! function that the module mirrors, so a change in check.py or addendum_a.py maps to one place here.

pub mod addendum_a;
pub mod banned;
pub mod banned_data;
pub mod check;
pub mod draft;
pub mod py;
pub mod pyre;
pub mod ui_strings;
