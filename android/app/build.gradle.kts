plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

val haul = System.getenv("HAUL_VERSION") ?: rootDir.resolve("../app/VERSION").readText().trim()
val (major, minor, patch) = haul.split(".").map(String::toInt)

android {
    namespace = "io.github.zubaerahmed13.haul"
    compileSdk = 35
    defaultConfig {
        // Android tells this name to every website opened in the built-in browser, and offers no way to stop that.
        // So it says nothing about who made or uses the app. It can never change, or updates stop working.
        applicationId = "app.hl.browser"
        minSdk = 26
        targetSdk = 34
        versionCode = major * 10000 + minor * 100 + patch
        versionName = haul
        // Phones are arm; the computer kind is only for the automatic tests on a pretend phone.
        ndk { abiFilters += (System.getenv("HAUL_ABIS") ?: "arm64-v8a,armeabi-v7a").split(",") }
    }
    signingConfigs {
        create("haul") {
            storeFile = rootDir.resolve("haul.p12")
            storeType = "pkcs12"
            keyAlias = "haul"
            storePassword = System.getenv("ANDROID_KEY_PASSWORD")
            keyPassword = System.getenv("ANDROID_KEY_PASSWORD")
        }
    }
    buildTypes {
        release {
            isMinifyEnabled = false
            if (!System.getenv("ANDROID_KEY_PASSWORD").isNullOrEmpty()) signingConfig = signingConfigs.getByName("haul")
        }
    }
    buildFeatures { buildConfig = true }
    // Python, FFmpeg and aria2 are programs, so Android must unpack them as files.
    packaging { jniLibs { useLegacyPackaging = true } }
    androidResources { noCompress += "zip" }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    lint { checkReleaseBuilds = false }
}

dependencies {
    implementation("androidx.webkit:webkit:1.12.1")
    implementation("io.github.junkfood02.youtubedl-android:library:0.18.1")
    implementation("io.github.junkfood02.youtubedl-android:ffmpeg:0.18.1")
    implementation("io.github.junkfood02.youtubedl-android:aria2c:0.18.1")
}
