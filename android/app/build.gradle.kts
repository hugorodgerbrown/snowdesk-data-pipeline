// android/app/build.gradle.kts — the widget app. One module, no product flavours.
//
// The debug build reads staging (main deploys there); the release build reads
// production. Override either with -PsnowdeskBaseUrl=https://… on the command line.
plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

val baseUrlOverride = providers.gradleProperty("snowdeskBaseUrl").orNull

android {
    namespace = "info.snowdesk.widget"
    compileSdk = 35

    defaultConfig {
        applicationId = "info.snowdesk.widget"
        minSdk = 26
        targetSdk = 35
        versionCode = 1
        versionName = "0.1.0"
    }

    // A committed debug key (the stock "android" passwords, not a secret), so
    // every CI build is signed alike and installs over the last one.
    signingConfigs {
        getByName("debug") {
            storeFile = file("debug.keystore")
            storePassword = "android"
            keyAlias = "androiddebugkey"
            keyPassword = "android"
        }
    }

    buildTypes {
        debug {
            signingConfig = signingConfigs.getByName("debug")
            applicationIdSuffix = ".debug"
            buildConfigField(
                "String",
                "SNOWDESK_BASE_URL",
                "\"${baseUrlOverride ?: "https://staging.snowdesk.info"}\"",
            )
        }
        release {
            isMinifyEnabled = false
            buildConfigField(
                "String",
                "SNOWDESK_BASE_URL",
                "\"${baseUrlOverride ?: "https://snowdesk.info"}\"",
            )
        }
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }

    testOptions {
        unitTests.isReturnDefaultValues = true
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.activity:activity-compose:1.10.1")
    implementation(platform("androidx.compose:compose-bom:2025.04.01"))
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.glance:glance-appwidget:1.1.1")
    implementation("androidx.datastore:datastore-preferences:1.1.4")
    implementation("androidx.work:work-runtime-ktx:2.10.1")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.10.2")

    testImplementation("junit:junit:4.13.2")
    // The JVM's own org.json, so the parser tests run without a device.
    testImplementation("org.json:json:20250107")
}
