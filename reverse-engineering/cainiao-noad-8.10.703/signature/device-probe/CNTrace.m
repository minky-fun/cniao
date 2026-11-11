#import <Foundation/Foundation.h>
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

static void install_hooks(void);
static void trace_event(const char *event, uint64_t value);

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
    return result;
}

// Record whether MiddleTierPlugin returned a usable router.
static uintptr_t traced_middle_initialize(id self, SEL selector, uintptr_t input) {
    trace_event("middle_enter", true);
    uintptr_t result = middle_initialize_original(self, selector, input);
    trace_event("middle_return_nonzero", result != 0);
    trace_sdk_state();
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
    uintptr_t result = security_private_initialize_original(self, selector, auth_code, bundle_path);
    trace_event("security_private_return_positive", (intptr_t)result > 0);
    trace_sdk_state();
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
    trace_event("main_class_on_main_queue", objc_getClass("MainPlugin") != Nil);
    trace_event("middle_class_on_main_queue", objc_getClass("MiddleTierPlugin") != Nil);
    Class main_class = objc_getClass("MainPlugin");
    Class middle_class = objc_getClass("MiddleTierPlugin");
    trace_event("main_class_method_available", main_class != Nil && class_getClassMethod(main_class, @selector(initializePlugin:)) != NULL);
    trace_event("middle_class_method_available", middle_class != Nil && class_getClassMethod(middle_class, @selector(initializePlugin:)) != NULL);
    trace_sdk_state();
}

// Retry installation as images load; the constructor also handles already loaded classes.
static void image_added(const struct mach_header *header, intptr_t slide) {
    (void)header;
    (void)slide;
    install_hooks();
}

// Start the probe before the app's own startup code runs.
__attribute__((constructor)) static void start_probe(void) {
    image_matches = matches_target_image();
    trace_event("target_uuid_match", image_matches);
    if (!image_matches) return;
    install_hooks();
    _dyld_register_func_for_add_image(image_added);
    dispatch_async_f(dispatch_get_main_queue(), NULL, install_hooks_on_main_queue);
}
