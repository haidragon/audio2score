fn main() {
    // 强制 fluent-dark 深色样式：原生控件(Button/ComboBox/CheckBox/GroupBox)自动深色，
    // 避免浅色控件在深色背景上渲染成白块、白字看不清的问题。
    let config = slint_build::CompilerConfiguration::new()
        .with_style("fluent-dark".into());
    slint_build::compile_with_config("src/main.slint", config).unwrap();
}
