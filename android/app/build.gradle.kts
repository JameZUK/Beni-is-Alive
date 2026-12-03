import java.util.Properties

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
    alias(libs.plugins.chaquopy)
}

// Release signing (android/release.sh): a keystore.properties kept OUTSIDE the repository, by default
// ~/.config/beni-android/keystore.properties (storeFile, storePassword, keyAlias, keyPassword), or the path in
// -PbeniSigning=... Without one, release builds come out unsigned.
val releaseSigning = Properties().apply {
    val f = file((project.findProperty("beniSigning") as String?)
        ?: "${System.getProperty("user.home")}/.config/beni-android/keystore.properties")
    if (f.isFile) f.inputStream().use { load(it) }
}

android {
    namespace = "uk.co.jmuk.beni"
    compileSdk = 36

    defaultConfig {
        applicationId = "uk.co.jmuk.beni"
        minSdk = 26
        targetSdk = 36
        versionCode = 2
        versionName = "0.1.1"

        // The gateway PWA the shell loads. Override per build with -PbeniUrl=... or edit here.
        val beniUrl = (project.findProperty("beniUrl") as String?) ?: "https://beni-local.home.arpa:3001"
        buildConfigField("String", "GATEWAY_URL", "\"$beniUrl\"")

        // Away mode runs the gateway itself on the phone (Chaquopy): Python, ffmpeg and ONNX Runtime per ABI.
        // Phones are arm64; add the emulator's x86_64 with -PbeniEmulator=true (it doubles the APK's size).
        ndk {
            abiFilters += "arm64-v8a"
            if (project.findProperty("beniEmulator") == "true") abiFilters += "x86_64"
        }
    }

    // The bundled ffmpeg (jniLibs/<abi>/libffmpeg.so, android/ffmpeg/build.sh) is run as a program, which
    // Android allows only from the extracted native-library directory.
    packaging { jniLibs { useLegacyPackaging = true } }

    buildFeatures {
        buildConfig = true
    }

    signingConfigs {
        if (releaseSigning.getProperty("storeFile") != null) {
            create("release") {
                storeFile = file(releaseSigning.getProperty("storeFile"))
                storePassword = releaseSigning.getProperty("storePassword")
                keyAlias = releaseSigning.getProperty("keyAlias")
                keyPassword = releaseSigning.getProperty("keyPassword")
            }
        }
    }

    buildTypes {
        release {
            signingConfig = signingConfigs.findByName("release")
            isMinifyEnabled = false
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }

    sourceSets {
        getByName("main") {
            java.srcDirs("src/main/kotlin")
            assets.srcDir(layout.buildDirectory.dir("generated/pocket-assets"))   // the web app (syncWebApp)
        }
        getByName("test") { java.srcDirs("src/test/kotlin") }
    }

    testOptions {
        unitTests.isReturnDefaultValues = true
    }
}

dependencies {
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.activity)
    implementation(libs.material)
    implementation(libs.bouncycastle) // X25519 (JCA X25519 needs API 33; we target API 26)
    implementation(libs.coroutines.android)
    implementation(libs.onnxruntime.android) // Beni's wake word in away mode (python/onnxruntime.py)
    testImplementation(libs.junit)
}

// ---------------------------------------------------------------- away mode: the gateway on the phone
// The gateway's own Python (app/gateway/beni + server) runs inside the app, with the pure-Python package set in
// app/gateway/requirements-android.txt (numpy, cryptography and cffi come prebuilt from Chaquopy's repository).
// Chaquopy needs Python 3.13 on the build machine: on PATH as python3.13, or set beniBuildPython in
// ~/.gradle/gradle.properties.
chaquopy {
    defaultConfig {
        version = "3.13"
        (findProperty("beniBuildPython") as String?)?.let { buildPython(it) }
        pip {
            options("--no-deps")                                   // the file is a complete, pinned list
            install("-r", "../../app/gateway/requirements-android.txt")
            install("-r", "../../app/gateway/requirements-android-native.txt")    // Chaquopy's libffi, OpenBLAS…
        }
        extractPackages("beni", "server", "certifi")               // their data files are read by path
    }
    sourceSets {
        getByName("main") { srcDir(layout.buildDirectory.dir("generated/gateway-python")) }
    }
}

val gatewayDir = rootProject.file("../app/gateway")
val webDist = rootProject.file("../app/web/dist")

val syncGatewayPython by tasks.registering(Sync::class) {
    from(gatewayDir) {
        include("beni/**", "server/**")
        exclude("**/__pycache__/**", "**/*.pyc")
    }
    into(layout.buildDirectory.dir("generated/gateway-python"))
}

// Beni's own wake-word models ("Beni Beni"), from Beni's firmware (re_work/artifacts, not in git). Without them
// away mode still works, just without the hands-free wake word.
val kwsModels = rootProject.file("../re_work/artifacts/firmware/fs/mondo/etc/models")

val syncKwsModels by tasks.registering(Sync::class) {
    from(kwsModels) { include("melspectrogram.onnx", "embedding_model.onnx", "BeniFocus275.onnx") }
    into(layout.buildDirectory.dir("generated/pocket-assets/kws"))
}

val syncWebApp by tasks.registering(Sync::class) {
    doFirst {
        check(File(webDist, "index.html").exists()) { "Build the web app first: cd app/web && npm run build" }
    }
    from(webDist)
    into(layout.buildDirectory.dir("generated/pocket-assets/web"))
    dependsOn(syncKwsModels)
}

val checkFfmpeg by tasks.registering {
    val bin = file("src/main/jniLibs/arm64-v8a/libffmpeg.so")
    doLast { check(bin.exists()) { "Build the bundled ffmpeg first: android/ffmpeg/build.sh (about a minute)" } }
}

tasks.named("preBuild") { dependsOn(syncGatewayPython, syncWebApp, checkFfmpeg) }

// Everything is pip-installed with --no-deps, so check that each package's requirements are there (a missing one,
// like Chaquopy's libffi for cffi, would otherwise only fail on the phone, at import).
listOf("Debug", "Release").forEach { v ->
    val check = tasks.register<Exec>("check${v}PythonDeps") {
        val py = (findProperty("beniBuildPython") as String?) ?: "python3.13"
        commandLine(py, rootProject.file("check_python_deps.py").path,
            layout.buildDirectory.dir("python/pip/${v.lowercase()}").get().asFile.path)
    }
    tasks.matching { it.name == "generate${v}PythonRequirementsAssets" }.configureEach { finalizedBy(check) }
}
tasks.matching { it.name.endsWith("PythonSources") }.configureEach { dependsOn(syncGatewayPython) }
tasks.matching { it.name.endsWith("Assets") || it.name.contains("Lint") }.configureEach { dependsOn(syncWebApp) }
