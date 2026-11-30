/* Dedicated, non-CLI Python host for BonusRadar 微信读取器.
 * No -c, script paths, or interpreter flags; request 走 stdin。 */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <CoreFoundation/CoreFoundation.h>
#include <Security/Security.h>
#include <mach-o/dyld.h>
#include <limits.h>
#include <unistd.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>

static int verify_bundle(const char *path) {
    CFURLRef url = CFURLCreateFromFileSystemRepresentation(NULL, (const UInt8 *)path, strlen(path), true);
    SecStaticCodeRef code = NULL;
    OSStatus result = SecStaticCodeCreateWithPath(url, kSecCSDefaultFlags, &code);
    if (result == errSecSuccess)
        result = SecStaticCodeCheckValidity(code, kSecCSStrictValidate | kSecCSCheckNestedCode, NULL);
    if (code) CFRelease(code);
    CFRelease(url);
    return result == errSecSuccess;
}

int main(int argc, char **argv) {
    if (argc > 2 || (argc == 2 && strcmp(argv[1], "--check") != 0)) {
        fputs("Reader accepts a bounded JSON request or --check only.\n", stderr);
        return 64;
    }
    char executable[PATH_MAX], resolved[PATH_MAX], bundle[PATH_MAX], resources[PATH_MAX];
    uint32_t size = sizeof(executable);
    if (_NSGetExecutablePath(executable, &size) || !realpath(executable, resolved)) return 70;
    char *slash = strrchr(resolved, '/');
    if (!slash) return 70;
    *slash = 0; /* Contents/MacOS */
    slash = strrchr(resolved, '/');
    if (!slash) return 70;
    *slash = 0; /* Contents */
    if ((unsigned long)snprintf(resources, sizeof(resources), "%s/Resources", resolved) >= sizeof(resources)) return 70;
    slash = strrchr(resolved, '/');
    if (!slash) return 70;
    *slash = 0;
    snprintf(bundle, sizeof(bundle), "%s", resolved);
    if (!verify_bundle(bundle)) {
        fputs("Reader signature/resources invalid; rebuild and authorize the dedicated app.\n", stderr);
        return 77;
    }
    /* Do not allow subprocess lookup, Python env vars or the current directory to select code. */
    setenv("PATH", "/usr/bin:/bin", 1);
    setenv("LC_CTYPE", "UTF-8", 1);
    unsetenv("PYTHONPATH"); unsetenv("PYTHONHOME"); unsetenv("PYTHONSTARTUP");
    unsetenv("DYLD_INSERT_LIBRARIES"); unsetenv("DYLD_LIBRARY_PATH");
    PyConfig config;
    PyConfig_InitIsolatedConfig(&config);
    config.use_environment = 0;
    config.user_site_directory = 0;
    config.site_import = 0;
    config.write_bytecode = 0;
    config.safe_path = 1;
    config.parse_argv = 0;
    config.install_signal_handlers = 1;
    PyStatus status;
    wchar_t *wide_resources = Py_DecodeLocale(resources, NULL);
    char runtime[PATH_MAX];
    snprintf(runtime, sizeof(runtime), "%s/runtime", resources);
    wchar_t *wide_home = Py_DecodeLocale(runtime, NULL);
    status = PyConfig_SetString(&config, &config.home, wide_home);
    if (PyStatus_Exception(status)) goto fail;
    config.module_search_paths_set = 1;
    char path[PATH_MAX];
    const char *suffixes[] = {"/lib/python3.14", "/lib/python3.14/lib-dynload", NULL};
    for (int i = 0; suffixes[i]; i++) {
        snprintf(path, sizeof(path), "%s%s", runtime, suffixes[i]);
        wchar_t *wide_path = Py_DecodeLocale(path, NULL);
        status = PyWideStringList_Append(&config.module_search_paths, wide_path);
        PyMem_RawFree(wide_path);
        if (PyStatus_Exception(status)) goto fail;
    }
    status = PyWideStringList_Append(&config.module_search_paths, wide_resources);
    if (PyStatus_Exception(status)) goto fail;
    status = PyConfig_SetBytesArgv(&config, argc, argv);
    if (PyStatus_Exception(status)) goto fail;
    status = Py_InitializeFromConfig(&config);
    if (PyStatus_Exception(status)) goto fail;
    PyConfig_Clear(&config);
    PyMem_RawFree(wide_resources); PyMem_RawFree(wide_home);
    int result = PyRun_SimpleString("import activity_entry\n_reader_exit_code = 0\nactivity_entry.main()\n");
    int exit_code = 0;
    if (result == 0) {
        PyObject *globals = PyModule_GetDict(PyImport_AddModule("__main__"));
        PyObject *value = PyDict_GetItemString(globals, "_reader_exit_code");
        if (value && PyLong_Check(value)) exit_code = (int)PyLong_AsLong(value);
    }
    if (Py_FinalizeEx() < 0) return 120;
    return exit_code;
fail:
    fputs("Dedicated reader runtime initialization failed.\n", stderr);
    PyConfig_Clear(&config);
    PyMem_RawFree(wide_resources); PyMem_RawFree(wide_home);
    return 70;
}
