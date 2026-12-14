plugins {
    alias(libs.plugins.android.application)
}

android {
    namespace = "com.celcampro"
    compileSdk = 37

    defaultConfig {
        applicationId = "com.celcampro"
        minSdk = 26
        targetSdk = 37
        versionCode = 1
        versionName = "1.0.0"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildFeatures {
        // UI em Android Views + View Binding (sem Jetpack Compose).
        viewBinding = true
    }

    testOptions {
        // android.util.Log etc. viram no-op nos testes JVM (ex.: ServidorStreamTest com sockets reais).
        unitTests.isReturnDefaultValues = true
    }

    lint {
        // Textos em português: o corretor ortográfico do lint é em inglês.
        disable += "Typos"
    }
}

kotlin {
    jvmToolchain(17)
}

dependencies {
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.appcompat)
    implementation(libs.androidx.activity.ktx)
    implementation(libs.androidx.constraintlayout)
    implementation(libs.androidx.fragment.ktx)
    implementation(libs.androidx.lifecycle.viewmodel.ktx)
    implementation(libs.androidx.lifecycle.runtime.ktx)
    implementation(libs.androidx.lifecycle.service)
    implementation(libs.material)
    implementation(libs.kotlinx.coroutines.android)

    testImplementation(libs.junit)
    testImplementation(libs.kotlinx.coroutines.test)
}
