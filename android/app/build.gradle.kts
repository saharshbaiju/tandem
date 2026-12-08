plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// Which store the build is for: "github" (the default: Tandem.apk on GitHub
// Releases, exactly as before) or "play" (Google Play, built with
// ./gradlew bundleRelease -Ptandem.store=play; see docs/PLAY_STORE.md).
// Play builds leave out the GitHub update check: Play updates the app itself,
// and Play's policy forbids pointing users to updates from anywhere else.
val store = (project.findProperty("tandem.store") as String?) ?: "github"
require(store == "github" || store == "play") {
    "-Ptandem.store must be github or play, not $store"
}

android {
    namespace = "io.github.saharshbaiju.tandem"
    compileSdk = 36

    defaultConfig {
        applicationId = "io.github.saharshbaiju.tandem"
        minSdk = 26
        targetSdk = 36
        versionCode = 19
        versionName = "0.10.0"
        buildConfigField("String", "STORE", "\"$store\"")
        buildConfigField("boolean", "UPDATE_CHECK", (store == "github").toString())
    }

    // Release signing. The keystore lives OUTSIDE the repo; point at it with
    // env vars or ~/.gradle/gradle.properties (see docs/RELEASING.md):
    //   TANDEM_KEYSTORE, TANDEM_KEYSTORE_PASSWORD, TANDEM_KEY_ALIAS, TANDEM_KEY_PASSWORD
    // (the ASEXT_* names from before the rename to Tandem still work).
    // Without them, release builds fall back to the debug key (local testing only).
    fun lookup(name: String): String? =
        System.getenv(name) ?: (project.findProperty(name) as String?)
    fun secret(name: String): String? =
        lookup(name) ?: lookup(name.replaceFirst("TANDEM_", "ASEXT_"))
    val releaseKeystore = secret("TANDEM_KEYSTORE")?.let { file(it) }?.takeIf { it.exists() }

    signingConfigs {
        if (releaseKeystore != null) {
            create("release") {
                storeFile = releaseKeystore
                storePassword = secret("TANDEM_KEYSTORE_PASSWORD")
                keyAlias = secret("TANDEM_KEY_ALIAS") ?: "amvd"
                keyPassword = secret("TANDEM_KEY_PASSWORD") ?: secret("TANDEM_KEYSTORE_PASSWORD")
            }
        }
    }

    buildTypes {
        // Debug builds get their own package id and name, so they install next
        // to the release app (different signing keys can't replace each other)
        // and a test build never removes the working one.
        debug {
            applicationIdSuffix = ".debug"
            versionNameSuffix = "-debug"
        }
        release {
            isMinifyEnabled = false
            signingConfig = if (releaseKeystore != null) signingConfigs.getByName("release")
                            else signingConfigs.getByName("debug")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
    buildFeatures {
        viewBinding = true
        buildConfig = true
    }

    // A Play upload signed with the debug key is refused by Play anyway;
    // stop early with the reason instead.
    if (store == "play" && releaseKeystore == null) {
        tasks.matching { it.name == "bundleRelease" || it.name == "assembleRelease" }
            .configureEach {
                doFirst {
                    throw GradleException("Play builds need the release key: set " +
                        "TANDEM_KEYSTORE and its passwords (docs/RELEASING.md)")
                }
            }
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("androidx.activity:activity-ktx:1.9.3")
    // Material 3 (Material You): dynamic color, cards, buttons, text fields.
    implementation("com.google.android.material:material:1.12.0")
    // Google code scanner: Play-services hosted QR scanner UI, no camera
    // permission needed in this app.
    implementation("com.google.android.gms:play-services-code-scanner:16.1.0")
    // JVM unit tests (./gradlew testDebugUnitTest): pure logic only.
    testImplementation("junit:junit:4.13.2")
}
