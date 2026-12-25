package io.github.zubaerahmed13.haul

import android.app.Application

class App : Application() {
    override fun onCreate() {
        super.onCreate()
        Engine.begin(this)
    }
}
