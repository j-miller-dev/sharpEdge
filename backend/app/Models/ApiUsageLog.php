<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Model;

class ApiUsageLog extends Model
{
    public $timestamps = false;

    protected $guarded = [];

    protected $casts = ['params' => 'array', 'captured_at' => 'datetime'];
}
