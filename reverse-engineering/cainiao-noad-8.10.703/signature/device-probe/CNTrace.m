#import <Foundation/Foundation.h>
#import <UIKit/UIKit.h>
#import <dispatch/dispatch.h>
#import <mach-o/dyld.h>
#import <mach-o/loader.h>
#import <objc/message.h>
#import <objc/runtime.h>
#include <mach/mach.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static uintptr_t (*main_initialize_original)(id, SEL, uintptr_t);
static uintptr_t (*middle_initialize_original)(id, SEL, uintptr_t);
static uintptr_t (*security_initialize_original)(id, SEL, uintptr_t, uintptr_t);
static uintptr_t (*security_private_initialize_original)(id, SEL, uintptr_t, uintptr_t);
static uintptr_t (*mtop_sign_original)(id, SEL, uintptr_t, uintptr_t);
static uintptr_t (*legacy_sign_original)(id, SEL, uintptr_t, uintptr_t);
static uintptr_t (*middle_sign_original)(id, SEL, uintptr_t, uintptr_t);
static uintptr_t (*secure_sign_original)(id, SEL, uintptr_t, uintptr_t);
static uintptr_t (*mini_wua_original)(id, SEL, uintptr_t, uintptr_t);
static uintptr_t (*wua_original)(id, SEL, uintptr_t, uintptr_t);
static uintptr_t (*unified_factors_original)(id, SEL, uintptr_t, uintptr_t);
static bool main_hooked;
static bool middle_hooked;
static bool security_hooked;
static bool security_private_hooked;
static bool mtop_sign_hooked;
static bool legacy_sign_hooked;
static bool middle_sign_hooked;
static bool secure_sign_hooked;
static bool secure_sign_returns_object;
static bool mini_wua_hooked;
static bool wua_hooked;
static bool unified_factors_hooked;
static bool unified_factors_returns_object;
static bool image_matches;
static pthread_mutex_t hook_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t snapshot_lock = PTHREAD_MUTEX_INITIALIZER;
static unsigned snapshot_sequence;
static unsigned unified_snapshot_count;
static pthread_mutex_t sample_lock = PTHREAD_MUTEX_INITIALIZER;
const char CNTraceBuild[] = "CNTrace:9:sdk-metadata";

static void install_hooks(void);
static void trace_event(const char *event, uint64_t value);

// Copy bounded bytes through Mach so stale or unavailable guest pointers cannot fault the probe.
static bool read_bytes(uintptr_t address, void *value, size_t size) {
    if (address == 0 || size == 0 || size > 256) return false;
    vm_size_t bytes_read = 0;
    kern_return_t result = vm_read_overwrite(mach_task_self(), (vm_address_t)address,
                                             size, (vm_address_t)value, &bytes_read);
    return result == KERN_SUCCESS && bytes_read == size;
}

// Read a pointer from this process without dereferencing an unverified address.
static bool read_pointer(uintptr_t address, uintptr_t *value) {
    vm_size_t bytes_read = 0;
    kern_return_t result = vm_read_overwrite(mach_task_self(), (vm_address_t)address,
                                             sizeof(*value), (vm_address_t)value, &bytes_read);
    return result == KERN_SUCCESS && bytes_read == sizeof(*value);
}

// Write only event names and small status values to the app's Documents directory.
static void trace_event(const char *event, uint64_t value) {
    const char *home = getenv("HOME");
    if (home == NULL) return;
    char path[1024];
    int path_length = snprintf(path, sizeof(path), "%s/Documents/CNTrace.log", home);
    if (path_length < 0 || (size_t)path_length >= sizeof(path)) return;
    int fd = open(path, O_WRONLY | O_CREAT | O_APPEND, 0600);
    if (fd < 0) return;
    char line[160];
    int length = snprintf(line, sizeof(line), "%lld %s %llu\n", (long long)time(NULL), event,
                          (unsigned long long)value);
    if (length > 0 && (size_t)length < sizeof(line)) (void)write(fd, line, (size_t)length);
    close(fd);
}

// Give each fixed metadata field a bounded numeric event without logging pointers or values.
static void trace_field_event(const char *prefix, const char *suffix, uint64_t value) {
    char event[96];
    int length = snprintf(event, sizeof(event), "%s_%s", prefix, suffix);
    if (length > 0 && (size_t)length < sizeof(event)) trace_event(event, value);
}

// Inspect only the verified wrapper header and compare masked public metadata without decoding it into a log.
static void trace_public_metadata(uintptr_t context, uintptr_t offset, const char *prefix,
                                  uintptr_t method_offset, uintptr_t expected_method, NSString *expected) {
    uintptr_t field = 0, method = 0;
    bool field_readable = read_pointer(context + offset, &field);
    bool method_readable = read_pointer(context + method_offset, &method);
    uintptr_t slide = (uintptr_t)_dyld_get_image_vmaddr_slide(0);
    bool method_matches = method_readable && method == expected_method + slide;
    trace_field_event(prefix, "slot_readable", field_readable);
    trace_field_event(prefix, "present", field_readable && field != 0);
    trace_field_event(prefix, "callback_matches", method_matches);
    if (!field_readable || field == 0 || !method_matches) return;
    struct { uintptr_t bytes; int32_t length; uint32_t capacity; } header = {0};
    bool header_readable = read_bytes(field, &header, sizeof(header));
    bool bounded = header_readable && header.length >= 0 && header.length <= 256
                   && (uint32_t)header.length <= header.capacity;
    trace_field_event(prefix, "header_readable", header_readable);
    trace_field_event(prefix, "length_bounded", bounded);
    if (!bounded) return;
    trace_field_event(prefix, "length", (uint32_t)header.length);
    if (expected == nil || ![expected isKindOfClass:[NSString class]]) return;
    const char *candidate = [expected UTF8String];
    if (candidate == NULL) return;
    size_t candidate_length = strnlen(candidate, 257);
    trace_field_event(prefix, "source_available", candidate_length <= 256);
    if (candidate_length > 256) return;
    unsigned char key = 0, masked[256] = {0};
    bool key_readable = read_bytes(0x1068f9ea5 + slide, &key, sizeof(key));
    bool buffer_readable = header.length == 0 || read_bytes(header.bytes, masked, (size_t)header.length);
    trace_field_event(prefix, "buffer_readable", buffer_readable);
    trace_field_event(prefix, "runtime_byte_readable", key_readable);
    if (!buffer_readable || !key_readable) return;
    bool matches = candidate_length == (size_t)header.length;
    for (size_t index = 0; matches && index < candidate_length; index++) {
        matches = masked[index] == ((unsigned char)candidate[index] ^ key);
    }
    trace_field_event(prefix, "matches_source", matches);
}

// Snapshot verified SDK fields at bounded lifecycle points; never call SDK callbacks or change their slots.
static void trace_sdk_snapshot(unsigned stage) {
    if (!image_matches) return;
    if (pthread_mutex_trylock(&snapshot_lock) != 0) {
        trace_event("snapshot_skipped_busy", stage);
        return;
    }
    unsigned sequence = ++snapshot_sequence;
    trace_event("snapshot_begin", sequence);
    trace_event("snapshot_stage", stage);
    uintptr_t slide = (uintptr_t)_dyld_get_image_vmaddr_slide(0);
    uintptr_t context = 0, helper = 0;
    bool readable = read_pointer(0x1068f9e78 + slide, &context);
    trace_event("snapshot_sdk_readable", readable);
    trace_event("snapshot_sdk_present", readable && context != 0);
    bool helper_readable = read_pointer(0x1068f1bc0 + slide, &helper);
    trace_event("snapshot_helper_present", helper_readable && helper != 0);
    if (readable && context != 0) {
        @autoreleasepool {
            NSBundle *bundle = [NSBundle mainBundle];
            trace_public_metadata(context, 0xa8, "sdk_a8", 0xb0, 0x102a715f4, bundle.bundleIdentifier);
            id version = [bundle objectForInfoDictionaryKey:@"CFBundleShortVersionString"];
            trace_public_metadata(context, 0xb8, "sdk_b8", 0xc0, 0x102a71610,
                                  [version isKindOfClass:[NSString class]] ? version : nil);
            trace_public_metadata(context, 0xc8, "sdk_c8", 0xd0, 0x102a7162c, [UIDevice currentDevice].systemVersion);
            trace_public_metadata(context, 0xd8, "sdk_d8", 0xe0, 0x102a71648, nil);
        }
    }
    trace_event("snapshot_end", sequence);
    pthread_mutex_unlock(&snapshot_lock);
}

// Check the main executable UUID before installing hooks for this fixed IPA.
static bool matches_target_image(void) {
    static const unsigned char expected[16] = {
        0xb1, 0x60, 0x8e, 0x9a, 0x42, 0x7d, 0x37, 0xad,
        0x9f, 0xc9, 0x26, 0x97, 0xb4, 0x6c, 0x18, 0x88
    };
    const struct mach_header *header = _dyld_get_image_header(0);
    if (header == NULL || header->magic != MH_MAGIC_64) return false;
    const struct mach_header_64 *header64 = (const struct mach_header_64 *)header;
    const unsigned char *command = (const unsigned char *)(header64 + 1);
    for (uint32_t index = 0; index < header64->ncmds; index++) {
        const struct load_command *load = (const struct load_command *)command;
        if (load->cmdsize < sizeof(*load)) return false;
        if (load->cmd == LC_UUID) {
            if (load->cmdsize < sizeof(struct uuid_command)) return false;
            return memcmp(((const struct uuid_command *)load)->uuid, expected, sizeof(expected)) == 0;
        }
        command += load->cmdsize;
    }
    return false;
}

// Record whether the fixed binary's dispatcher and SDK context slots are populated.
static void trace_sdk_state(void) {
    uintptr_t slide = (uintptr_t)_dyld_get_image_vmaddr_slide(0);
    uintptr_t dispatcher = 0;
    uintptr_t unified = 0;
    uintptr_t context = 0;
    bool dispatcher_read = read_pointer(0x1068f6788 + slide, &dispatcher);
    bool unified_read = read_pointer(0x1068fbe50 + slide, &unified);
    bool context_read = read_pointer(0x1068f9e78 + slide, &context);
    trace_event("global_slots_readable", dispatcher_read && unified_read && context_read);
    trace_event("open_dispatcher_present", dispatcher_read && dispatcher != 0);
    trace_event("unified_dispatcher_present", unified_read && unified != 0);
    trace_event("sdk_context_present", context_read && context != 0);
    if (context_read && context != 0) {
        uintptr_t auth_field = 0;
        uintptr_t config_field = 0;
        bool auth_read = read_pointer(context + 0x98, &auth_field);
        bool config_read = read_pointer(context + 0xa8, &config_field);
        trace_event("sdk_auth_field_present", auth_read && auth_field != 0);
        trace_event("sdk_config_field_present", config_read && config_field != 0);
    }
}

// Record whether MainPlugin returned a usable router without reading its inputs.
static uintptr_t traced_main_initialize(id self, SEL selector, uintptr_t input) {
    trace_event("main_enter", true);
    uintptr_t result = main_initialize_original(self, selector, input);
    trace_event("main_return_nonzero", result != 0);
    trace_sdk_state();
    trace_sdk_snapshot(1);
    return result;
}

// Record whether MiddleTierPlugin returned a usable router.
static uintptr_t traced_middle_initialize(id self, SEL selector, uintptr_t input) {
    trace_event("middle_enter", true);
    uintptr_t result = middle_initialize_original(self, selector, input);
    trace_event("middle_return_nonzero", result != 0);
    trace_sdk_state();
    trace_sdk_snapshot(2);
    return result;
}

// Record the public SecurityGuard initialization result without input contents.
static uintptr_t traced_security_initialize(id self, SEL selector, uintptr_t auth_code, uintptr_t bundle_path) {
    trace_event("security_enter", true);
    uintptr_t result = security_initialize_original(self, selector, auth_code, bundle_path);
    trace_event("security_return_positive", (intptr_t)result > 0);
    return result;
}

// Record the private SecurityGuard initialization result without input contents.
static uintptr_t traced_security_private_initialize(id self, SEL selector, uintptr_t auth_code, uintptr_t bundle_path) {
    trace_event("security_private_enter", true);
    trace_event("main_class_at_private", objc_getClass("MainPlugin") != Nil);
    trace_event("middle_class_at_private", objc_getClass("MiddleTierPlugin") != Nil);
    install_hooks();
    trace_event("private_auth_input_present", auth_code != 0);
    trace_event("private_bundle_input_present", bundle_path != 0);
    trace_sdk_snapshot(3);
    uintptr_t result = security_private_initialize_original(self, selector, auth_code, bundle_path);
    trace_event("security_private_return_positive", (intptr_t)result > 0);
    trace_sdk_state();
    trace_sdk_snapshot(4);
    return result;
}

// Observe the outer MTOP signing boundary without recording its request or signature.
static uintptr_t traced_mtop_sign(id self, SEL selector, uintptr_t parameters, uintptr_t input) {
    trace_event("mtop_sign_enter", true);
    uintptr_t result = mtop_sign_original(self, selector, parameters, input);
    trace_event("mtop_sign_return_nonzero", result != 0);
    return result;
}

// Observe the older security signing boundary without recording its inputs.
static uintptr_t traced_legacy_sign(id self, SEL selector, uintptr_t parameters, uintptr_t input) {
    trace_event("legacy_sign_enter", true);
    uintptr_t result = legacy_sign_original(self, selector, parameters, input);
    trace_event("legacy_sign_return_nonzero", result != 0);
    return result;
}

// Observe the MiddleTier signing boundary without reading the returned object.
static uintptr_t traced_middle_sign(id self, SEL selector, uintptr_t request, uintptr_t error) {
    trace_event("middle_sign_enter", true);
    uintptr_t result = middle_sign_original(self, selector, request, error);
    trace_event("middle_sign_return_nonzero", result != 0);
    return result;
}

// Observe the secure signature boundary without reading authCode or the result.
static uintptr_t traced_secure_sign(id self, SEL selector, uintptr_t request, uintptr_t auth_code) {
    trace_event("secure_sign_enter", true);
    uintptr_t (*send_request_type)(id, SEL) = (void *)objc_msgSend;
    uintptr_t request_type = send_request_type((id)request, @selector(requestType));
    trace_event("secure_sign_request_type", request_type);
    uintptr_t result = secure_sign_original(self, selector, request, auth_code);
    trace_event("secure_sign_return_nonzero", result != 0);
    bool is_string = secure_sign_returns_object && result != 0 && [(id)result isKindOfClass:[NSString class]];
    trace_event("secure_sign_is_string", is_string);
    if (is_string) trace_event("secure_sign_length", [(NSString *)result length]);
    return result;
}

// Observe whether MiddleTier generates a mini-wua value for the request.
static uintptr_t traced_mini_wua(id self, SEL selector, uintptr_t request, uintptr_t error) {
    trace_event("mini_wua_enter", true);
    uintptr_t result = mini_wua_original(self, selector, request, error);
    trace_event("mini_wua_return_nonzero", result != 0);
    return result;
}

// Observe whether MiddleTier generates a full wua value for the request.
static uintptr_t traced_wua(id self, SEL selector, uintptr_t request, uintptr_t error) {
    trace_event("wua_enter", true);
    uintptr_t result = wua_original(self, selector, request, error);
    trace_event("wua_return_nonzero", result != 0);
    return result;
}

// Observe whether UnifiedSecurity supplies security factors for the request.
static uintptr_t traced_unified_factors(id self, SEL selector, uintptr_t request, uintptr_t error) {
    trace_event("unified_factors_enter", true);
    pthread_mutex_lock(&sample_lock);
    bool sample = unified_snapshot_count++ < 2;
    pthread_mutex_unlock(&sample_lock);
    if (sample) trace_sdk_snapshot(5);
    uintptr_t result = unified_factors_original(self, selector, request, error);
    trace_event("unified_factors_return_nonzero", result != 0);
    bool is_dictionary = unified_factors_returns_object && result != 0 && [(id)result isKindOfClass:[NSDictionary class]];
    trace_event("unified_factors_is_dictionary", is_dictionary);
    if (is_dictionary) {
        NSDictionary *factors = (NSDictionary *)result;
        id x_sign = [factors objectForKey:@"x-sign"];
        id x_mini_wua = [factors objectForKey:@"x-mini-wua"];
        id x_sgext = [factors objectForKey:@"x-sgext"];
        trace_event("unified_factors_count", factors.count);
        trace_event("unified_has_x_sign", x_sign != nil);
        trace_event("unified_has_x_mini_wua", x_mini_wua != nil);
        trace_event("unified_has_x_sgext", x_sgext != nil);
        trace_event("unified_x_sign_length", [x_sign isKindOfClass:[NSString class]] ? [(NSString *)x_sign length] : 0);
        trace_event("unified_x_mini_wua_length", [x_mini_wua isKindOfClass:[NSString class]] ? [(NSString *)x_mini_wua length] : 0);
        trace_event("unified_x_sgext_length", [x_sgext isKindOfClass:[NSString class]] ? [(NSString *)x_sgext length] : 0);
    }
    if (sample) trace_sdk_snapshot(6);
    return result;
}

// Hook the one available method kind while preserving the original ABI registers.
static bool install_sign_hook(Class target, SEL selector, IMP replacement,
                              uintptr_t (**original)(id, SEL, uintptr_t, uintptr_t)) {
    if (target == Nil) return false;
    Method method = class_getInstanceMethod(target, selector);
    if (method == NULL) method = class_getClassMethod(target, selector);
    if (method == NULL) return false;
    *original = (void *)method_getImplementation(method);
    method_setImplementation(method, replacement);
    return true;
}

// Confirm Objective-C metadata declares an object return before inspecting it.
static bool method_returns_object(Class target, SEL selector) {
    if (target == Nil) return false;
    Method method = class_getInstanceMethod(target, selector);
    if (method == NULL) method = class_getClassMethod(target, selector);
    if (method == NULL) return false;
    char type[16] = {0};
    method_getReturnType(method, type, sizeof(type));
    return type[0] == '@';
}

// Install each hook once when its Objective-C class becomes available.
static void install_hooks(void) {
    if (!image_matches) return;
    pthread_mutex_lock(&hook_lock);
    Class main_class = objc_getClass("MainPlugin");
    if (!main_hooked && main_class != Nil) {
        Method method = class_getClassMethod(main_class, @selector(initializePlugin:));
        if (method != NULL) {
            main_initialize_original = (void *)method_getImplementation(method);
            method_setImplementation(method, (IMP)traced_main_initialize);
            main_hooked = true;
            trace_event("main_hooked", true);
        }
    }
    Class middle_class = objc_getClass("MiddleTierPlugin");
    if (!middle_hooked && middle_class != Nil) {
        Method method = class_getClassMethod(middle_class, @selector(initializePlugin:));
        if (method != NULL) {
            middle_initialize_original = (void *)method_getImplementation(method);
            method_setImplementation(method, (IMP)traced_middle_initialize);
            middle_hooked = true;
            trace_event("middle_hooked", true);
        }
    }
    Class security_class = objc_getClass("SecurityGuardOpenInitialize");
    if (security_class != Nil) {
        if (!security_hooked) {
            Method method = class_getInstanceMethod(security_class, @selector(initialize:withCustomBundlePath:));
            if (method != NULL) {
                security_initialize_original = (void *)method_getImplementation(method);
                method_setImplementation(method, (IMP)traced_security_initialize);
                security_hooked = true;
                trace_event("security_hooked", true);
            }
        }
        if (!security_private_hooked) {
            Method method = class_getInstanceMethod(security_class, @selector(privateInitialize:withCustomBundlePath:));
            if (method != NULL) {
                security_private_initialize_original = (void *)method_getImplementation(method);
                method_setImplementation(method, (IMP)traced_security_private_initialize);
                security_private_hooked = true;
                trace_event("security_private_hooked", true);
            }
        }
    }
    if (!mtop_sign_hooked) {
        mtop_sign_hooked = install_sign_hook(objc_getClass("TBSDKSecurity"), @selector(sign:input:),
                                             (IMP)traced_mtop_sign, &mtop_sign_original);
        if (mtop_sign_hooked) trace_event("mtop_sign_hooked", true);
    }
    if (!legacy_sign_hooked) {
        legacy_sign_hooked = install_sign_hook(objc_getClass("TBSDkSignUtility"), @selector(sign:input:),
                                               (IMP)traced_legacy_sign, &legacy_sign_original);
        if (legacy_sign_hooked) trace_event("legacy_sign_hooked", true);
    }
    if (!middle_sign_hooked) {
        middle_sign_hooked = install_sign_hook(objc_getClass("SecurityGuardOpenMiddleTierGeneric"), @selector(getSign:error:),
                                               (IMP)traced_middle_sign, &middle_sign_original);
        if (middle_sign_hooked) trace_event("middle_sign_hooked", true);
    }
    if (!secure_sign_hooked) {
        Class secure_class = objc_getClass("SecurityGuardOpenSecureSignature");
        secure_sign_returns_object = method_returns_object(secure_class, @selector(signRequest:authCode:));
        secure_sign_hooked = install_sign_hook(secure_class, @selector(signRequest:authCode:),
                                               (IMP)traced_secure_sign, &secure_sign_original);
        if (secure_sign_hooked) {
            trace_event("secure_sign_hooked", true);
            trace_event("secure_sign_object_return", secure_sign_returns_object);
        }
    }
    if (!mini_wua_hooked) {
        mini_wua_hooked = install_sign_hook(objc_getClass("SecurityGuardOpenMiddleTierGeneric"), @selector(getMiniWua:error:),
                                            (IMP)traced_mini_wua, &mini_wua_original);
        if (mini_wua_hooked) trace_event("mini_wua_hooked", true);
    }
    if (!wua_hooked) {
        wua_hooked = install_sign_hook(objc_getClass("SecurityGuardOpenMiddleTierGeneric"), @selector(getWua:error:),
                                       (IMP)traced_wua, &wua_original);
        if (wua_hooked) trace_event("wua_hooked", true);
    }
    if (!unified_factors_hooked) {
        Class unified_class = objc_getClass("SecurityGuardOpenUnifiedSecurity");
        unified_factors_returns_object = method_returns_object(unified_class, @selector(getSecurityFactors:error:));
        unified_factors_hooked = install_sign_hook(unified_class, @selector(getSecurityFactors:error:),
                                                   (IMP)traced_unified_factors, &unified_factors_original);
        if (unified_factors_hooked) {
            trace_event("unified_factors_hooked", true);
            trace_event("unified_factors_object_return", unified_factors_returns_object);
        }
    }
    pthread_mutex_unlock(&hook_lock);
}

// Retry once the main queue starts processing work after Objective-C class registration.
static void install_hooks_on_main_queue(void *context) {
    (void)context;
    install_hooks();
    NSOperatingSystemVersion version = [NSProcessInfo processInfo].operatingSystemVersion;
    trace_event("device_os_major", (uint64_t)version.majorVersion);
    trace_event("device_os_minor", (uint64_t)version.minorVersion);
    trace_event("device_os_patch", (uint64_t)version.patchVersion);
    trace_event("main_class_on_main_queue", objc_getClass("MainPlugin") != Nil);
    trace_event("middle_class_on_main_queue", objc_getClass("MiddleTierPlugin") != Nil);
    Class main_class = objc_getClass("MainPlugin");
    Class middle_class = objc_getClass("MiddleTierPlugin");
    trace_event("main_class_method_available", main_class != Nil && class_getClassMethod(main_class, @selector(initializePlugin:)) != NULL);
    trace_event("middle_class_method_available", middle_class != Nil && class_getClassMethod(middle_class, @selector(initializePlugin:)) != NULL);
    trace_sdk_state();
    trace_sdk_snapshot(7);
}

// Sample the same read-only fields after startup to cover initialization that finishes asynchronously.
static void trace_delayed_state(void *context) {
    unsigned stage = (unsigned)(uintptr_t)context;
    trace_sdk_snapshot(stage);
    if (stage == 10) trace_event("collection_window_complete", 1);
}

// Retry installation as images load; the constructor also handles already loaded classes.
static void image_added(const struct mach_header *header, intptr_t slide) {
    (void)header;
    (void)slide;
    install_hooks();
}

// Start the probe before the app's own startup code runs.
__attribute__((constructor)) static void start_probe(void) {
    trace_event("probe_revision", 9);
    trace_event("session_pid", (uint64_t)getpid());
    image_matches = matches_target_image();
    trace_event("target_uuid_match", image_matches);
    if (!image_matches) return;
    install_hooks();
    _dyld_register_func_for_add_image(image_added);
    dispatch_async_f(dispatch_get_main_queue(), NULL, install_hooks_on_main_queue);
    dispatch_after_f(dispatch_time(DISPATCH_TIME_NOW, 1 * NSEC_PER_SEC), dispatch_get_main_queue(),
                     (void *)(uintptr_t)8, trace_delayed_state);
    dispatch_after_f(dispatch_time(DISPATCH_TIME_NOW, 15 * NSEC_PER_SEC), dispatch_get_main_queue(),
                     (void *)(uintptr_t)9, trace_delayed_state);
    dispatch_after_f(dispatch_time(DISPATCH_TIME_NOW, 45 * NSEC_PER_SEC), dispatch_get_main_queue(),
                     (void *)(uintptr_t)10, trace_delayed_state);
}
